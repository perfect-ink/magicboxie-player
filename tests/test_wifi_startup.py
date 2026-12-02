from unittest.mock import patch

from player_app import wifi_startup


class Clock:
    def __init__(self):
        self.now = 0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


def test_connected_saved_wifi_requests_update_and_keeps_hotspot_off():
    with patch.object(wifi_startup, "load_networks", return_value=[]), \
            patch.object(wifi_startup, "nmcli"), \
            patch.object(wifi_startup, "connection_mode", return_value="infrastructure"), \
            patch.object(wifi_startup.subprocess, "run") as run:
        wifi_startup.main()
    run.assert_called_once_with(
        ["systemctl", "--no-block", "start", "magicboxie-self-update.service"],
        check=True, capture_output=True, text=True, timeout=5,
    )


def test_no_saved_wifi_starts_hotspot_after_thirty_seconds():
    clock = Clock()
    with patch.object(wifi_startup, "load_networks", return_value=[]), \
            patch.object(wifi_startup, "nmcli"), \
            patch.object(wifi_startup, "connection_mode", return_value=""), \
            patch.object(wifi_startup.time, "monotonic", clock.monotonic), \
            patch.object(wifi_startup.time, "sleep", clock.sleep), \
            patch.object(wifi_startup.subprocess, "run") as run:
        wifi_startup.main()
    assert clock.now == 30
    run.assert_called_once_with(["systemctl", "start", "magicboxie-hotspot.service"], check=True)


def test_saved_wifi_connecting_during_startup_prevents_fallback():
    clock = Clock()
    with patch.object(wifi_startup.time, "monotonic", clock.monotonic), \
            patch.object(wifi_startup.time, "sleep", clock.sleep), \
            patch.object(wifi_startup, "connection_mode", side_effect=["", "", "infrastructure"]):
        assert wifi_startup.wait_for_saved_wifi()
    assert clock.now == 2


def test_connection_at_end_of_window_is_accepted():
    clock = Clock()
    with patch.object(wifi_startup.time, "monotonic", clock.monotonic), \
            patch.object(wifi_startup.time, "sleep", clock.sleep), \
            patch.object(wifi_startup, "connection_mode", side_effect=[""] * 29 + ["infrastructure"]):
        assert wifi_startup.wait_for_saved_wifi()
    assert clock.now == 29


def test_existing_hotspot_is_preserved_without_waiting():
    clock = Clock()
    with patch.object(wifi_startup.time, "monotonic", clock.monotonic), \
            patch.object(wifi_startup.time, "sleep", clock.sleep), \
            patch.object(wifi_startup, "connection_mode", return_value="ap"):
        assert not wifi_startup.wait_for_saved_wifi()
    assert clock.now == 0


def test_client_connection_requires_activated_wlan_and_checks_profile_mode():
    with patch.object(wifi_startup, "nmcli", side_effect=["100 (connected)\nprofile-uuid", "infrastructure"]) as nmcli:
        assert wifi_startup.connection_mode() == "infrastructure"
    assert nmcli.call_args_list[0].args[-1] == "wlan0"
    assert nmcli.call_args_list[1].args[-2:] == ("uuid", "profile-uuid")
    for disconnected in ("", "30 (disconnected)\n", "70 (connecting)\nprofile-uuid"):
        with patch.object(wifi_startup, "nmcli", return_value=disconnected):
            assert wifi_startup.connection_mode() == ""


def test_nmcli_failure_does_not_count_as_a_connection():
    with patch.object(wifi_startup.subprocess, "run", side_effect=wifi_startup.subprocess.TimeoutExpired("nmcli", 2)):
        assert wifi_startup.connection_mode() == ""


def test_failed_update_request_keeps_saved_wifi_connected(caplog):
    with patch.object(wifi_startup, "restore_saved_networks"), \
            patch.object(wifi_startup, "nmcli"), \
            patch.object(wifi_startup, "connection_mode", return_value="infrastructure"), \
            patch.object(wifi_startup.subprocess, "run", side_effect=OSError("systemctl unavailable")) as run:
        wifi_startup.main()
    assert run.call_count == 1
    assert "keeping saved Wi-Fi connected" in caplog.text


def test_existing_hotspot_does_not_request_update():
    with patch.object(wifi_startup, "restore_saved_networks"), \
            patch.object(wifi_startup, "nmcli"), \
            patch.object(wifi_startup, "connection_mode", return_value="ap"), \
            patch.object(wifi_startup.subprocess, "run") as run:
        wifi_startup.main()
    run.assert_called_once_with(["systemctl", "start", "magicboxie-hotspot.service"], check=True)


def test_retry_does_nothing_on_saved_wifi():
    with patch.object(wifi_startup, "connection_mode", return_value="infrastructure"), \
            patch.object(wifi_startup.subprocess, "run") as run:
        wifi_startup.retry_saved_wifi()
    run.assert_not_called()


def test_retry_keeps_hotspot_up_while_clients_are_connected():
    station = wifi_startup.subprocess.CompletedProcess([], 0, stdout="Station aa:bb:cc:dd:ee:ff (on wlan0)\n")
    with patch.object(wifi_startup, "connection_mode", return_value="ap"), \
            patch.object(wifi_startup, "nmcli") as nmcli, \
            patch.object(wifi_startup.subprocess, "run", return_value=station) as run:
        wifi_startup.retry_saved_wifi()
    assert run.call_count == 1
    nmcli.assert_not_called()


def test_retry_assumes_clients_when_iw_is_unavailable():
    with patch.object(wifi_startup.subprocess, "run", side_effect=OSError("no iw")):
        assert wifi_startup.hotspot_has_clients()


def test_idle_hotspot_switches_to_saved_wifi_and_requests_update():
    with patch.object(wifi_startup, "connection_mode", return_value="ap"), \
            patch.object(wifi_startup, "hotspot_has_clients", return_value=False), \
            patch.object(wifi_startup, "wait_for_saved_wifi", return_value=True), \
            patch.object(wifi_startup, "nmcli") as nmcli, \
            patch.object(wifi_startup.subprocess, "run") as run:
        wifi_startup.retry_saved_wifi()
    nmcli.assert_any_call("connection", "down", "id", "magicboxie-hotspot", timeout=15)
    nmcli.assert_any_call("device", "wifi", "rescan", "ifname", "wlan0", timeout=10)
    assert [c.args[0] for c in run.call_args_list] == [
        ["systemctl", "stop", "magicboxie-hotspot.service"],
        ["systemctl", "--no-block", "start", "magicboxie-self-update.service"],
    ]


def test_idle_hotspot_comes_back_when_no_saved_wifi_connects():
    with patch.object(wifi_startup, "connection_mode", return_value="ap"), \
            patch.object(wifi_startup, "hotspot_has_clients", return_value=False), \
            patch.object(wifi_startup, "wait_for_saved_wifi", return_value=False), \
            patch.object(wifi_startup, "nmcli"), \
            patch.object(wifi_startup.subprocess, "run") as run:
        wifi_startup.retry_saved_wifi()
    assert run.call_args_list[-1].args[0] == ["systemctl", "start", "magicboxie-hotspot.service"]


def test_retry_flag_skips_startup_policy():
    with patch.object(wifi_startup.sys, "argv", ["wifi_startup.py", "--retry"]), \
            patch.object(wifi_startup, "retry_saved_wifi") as retry, \
            patch.object(wifi_startup, "restore_saved_networks") as restore:
        wifi_startup.main()
    retry.assert_called_once_with()
    restore.assert_not_called()


def test_profile_creation_gets_a_longer_timeout_and_logs_failure(caplog):
    error = wifi_startup.subprocess.CalledProcessError(4, "nmcli", stderr="Error: timeout")
    calls = []

    def run(command, **kwargs):
        calls.append((command, kwargs["timeout"]))
        if "add" in command:
            raise error
        return wifi_startup.subprocess.CompletedProcess(command, 0, stdout="")

    with patch.object(wifi_startup, "load_networks", return_value=[{"ssid": "Mitera", "password": "pw"}]), \
            patch.object(wifi_startup.subprocess, "run", side_effect=run):
        wifi_startup.restore_saved_networks()
    assert all(timeout == wifi_startup.PROFILE_TIMEOUT_SECONDS for _, timeout in calls)
    assert "nmcli connection add type failed: Error: timeout" in caplog.text
    assert "pw" not in caplog.text


def _ap_once():
    modes = iter(["ap"])
    return lambda timeout=2: next(modes, "")


def test_search_stops_hotspot_then_restores_it_when_nothing_connects():
    clock = Clock()
    with patch.object(wifi_startup, "load_networks", return_value=[]), \
            patch.object(wifi_startup, "nmcli") as nmcli, \
            patch.object(wifi_startup, "connection_mode", side_effect=iter(["ap"]).__next__ if False else _ap_once()), \
            patch.object(wifi_startup.time, "monotonic", clock.monotonic), \
            patch.object(wifi_startup.time, "sleep", clock.sleep), \
            patch.object(wifi_startup.subprocess, "run") as run:
        wifi_startup.search()
    commands = [call.args[0] for call in run.call_args_list]
    assert commands == [["systemctl", "stop", "magicboxie-hotspot.service"],
                        ["systemctl", "start", "magicboxie-hotspot.service"]]
    nmcli.assert_any_call("connection", "down", "id", "magicboxie-hotspot", timeout=15)
    assert clock.now >= 30


def _states(startup, search):
    def run(command, **kwargs):
        if command[:2] == ["systemctl", "is-active"]:
            state = startup if command[2] == "magicboxie-wifi-startup.service" else search
            return wifi_startup.subprocess.CompletedProcess(command, 0, stdout=state + "\n")
        return wifi_startup.subprocess.CompletedProcess(command, 0, stdout="")
    return run


def test_lost_saved_wifi_searches_then_starts_hotspot():
    with patch.object(wifi_startup, "connection_mode", return_value=""), \
            patch.object(wifi_startup, "wait_for_saved_wifi", return_value=False), \
            patch.object(wifi_startup, "nmcli") as nmcli, \
            patch.object(wifi_startup.subprocess, "run", side_effect=_states("active", "inactive")) as run:
        wifi_startup.retry_saved_wifi()
    nmcli.assert_called_once_with("device", "wifi", "rescan", "ifname", "wlan0", timeout=10)
    assert run.call_args_list[-1].args[0] == ["systemctl", "start", "magicboxie-hotspot.service"]


def test_retry_waits_for_boot_startup_and_settings_search():
    for startup, search in (("activating", "inactive"), ("active", "activating")):
        with patch.object(wifi_startup, "connection_mode", return_value=""), \
                patch.object(wifi_startup, "finish_search") as finish, \
                patch.object(wifi_startup, "nmcli") as nmcli, \
                patch.object(wifi_startup.subprocess, "run", side_effect=_states(startup, search)):
            wifi_startup.retry_saved_wifi()
        finish.assert_not_called()
        nmcli.assert_not_called()


def test_retry_timer_alternates_every_thirty_seconds():
    from pathlib import Path
    timer = (Path(__file__).parent.parent / "pi/system/magicboxie-wifi-retry.timer").read_text()
    assert "OnUnitInactiveSec=30s" in timer
    assert "AccuracySec=1s" in timer
