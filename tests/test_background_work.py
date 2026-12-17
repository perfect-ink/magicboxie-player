import asyncio
import threading
from pathlib import Path
from unittest.mock import patch

from fakes import FakeLibrary, FakeMpv
from player_app.controllers.playback_controller import PlaybackController
from player_app.main import _prepare_startup
from player_app.models.protocol import Command, Opcode
from player_app.storage import run_io


def test_library_preparation_overlaps_player_start():
    async def scenario():
        player_started = threading.Event()
        scan_finished = threading.Event()

        class Library(FakeLibrary):
            def cleanup_partial_files(self):
                assert player_started.wait(1)

            def scan(self, *, fast):
                assert fast
                scan_finished.set()

        class Player:
            async def start(self):
                player_started.set()
                assert await asyncio.to_thread(scan_finished.wait, 1)

        await asyncio.wait_for(_prepare_startup(Library(), Player()), 2)
    asyncio.run(scenario())


def test_background_render_cannot_replace_new_movie():
    async def scenario():
        entered = threading.Event()
        release = threading.Event()
        player = FakeMpv()
        controller = PlaybackController(FakeLibrary(), player)

        def render(*args, **kwargs):
            entered.set()
            assert release.wait(2)
            return Path("/tmp/idle.png")

        with patch("player_app.controllers.playback_controller.render_idle_screen", side_effect=render):
            task = asyncio.create_task(controller.show_idle_screen())
            try:
                assert await asyncio.to_thread(entered.wait, 1)
                # Control remains responsive even while the renderer is blocked.
                await asyncio.wait_for(controller.handle_command(Command(Opcode.SELECT_MOVIE, 0)), 1)
            finally:
                release.set()
                await task
        assert player.loaded_path == FakeLibrary().path_for(0)
        assert player.shown_image_path is None
    asyncio.run(scenario())


def test_cancellation_waits_for_disk_worker_before_cleanup():
    async def scenario():
        entered = threading.Event()
        release = threading.Event()
        completed = threading.Event()

        def write():
            entered.set()
            assert release.wait(2)
            completed.set()

        task = asyncio.create_task(run_io(write))
        assert await asyncio.to_thread(entered.wait, 1)
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
        release.set()
        try:
            await task
        except asyncio.CancelledError:
            pass
        assert completed.is_set()
    asyncio.run(scenario())


def test_playback_persistence_does_not_block_event_loop(tmp_path):
    async def scenario():
        entered = threading.Event()
        release = threading.Event()
        player = FakeMpv()
        controller = PlaybackController(FakeLibrary(), player, tmp_path / "state.json")
        await controller.handle_command(Command(Opcode.SELECT_MOVIE, 0))
        player.position = 25

        def write(*args):
            entered.set()
            assert release.wait(2)

        with patch("player_app.controllers.playback_controller.write_json", side_effect=write):
            task = asyncio.create_task(controller.refresh_status())
            try:
                assert await asyncio.to_thread(entered.wait, 1)
                # An unrelated request can still run while fsync is blocked.
                assert controller.movies
                assert not task.done()
            finally:
                release.set()
                await task
    asyncio.run(scenario())


def test_workers_wait_for_startup_to_resume_the_movie():
    from player_app.main import _start_after_startup

    async def scenario():
        startup_decided = asyncio.Event()
        stop_event = asyncio.Event()
        started = asyncio.Event()

        async def worker():
            started.set()

        task = asyncio.create_task(_start_after_startup(worker, startup_decided, None, stop_event))
        await asyncio.sleep(0.05)
        assert not started.is_set()
        startup_decided.set()
        await asyncio.wait_for(task, 1)
        assert started.is_set()
    asyncio.run(scenario())


def test_workers_start_anyway_when_startup_takes_too_long():
    from player_app import main

    async def scenario():
        started = asyncio.Event()

        async def worker():
            started.set()

        with patch.object(main, "WORKER_START_MAX_WAIT_SECONDS", 0.05):
            await asyncio.wait_for(
                main._start_after_startup(worker, asyncio.Event(), None, asyncio.Event()), 1)
        assert started.is_set()
    asyncio.run(scenario())


def test_workers_wait_for_background_imports_and_skip_after_stop():
    from player_app.main import _start_after_startup

    async def scenario():
        release = threading.Event()
        preload = asyncio.create_task(asyncio.to_thread(release.wait, 2))
        decided = asyncio.Event()
        decided.set()
        stop_event = asyncio.Event()
        started = []

        async def worker():
            started.append(True)

        task = asyncio.create_task(_start_after_startup(worker, decided, preload, stop_event))
        await asyncio.sleep(0.05)
        assert not started
        stop_event.set()
        release.set()
        await asyncio.wait_for(task, 1)
        assert not started
    asyncio.run(scenario())


def test_prepare_startup_imports_worker_modules_in_background():
    async def scenario():
        class Library(FakeLibrary):
            def cleanup_partial_files(self):
                pass

            def scan(self, *, fast):
                pass

        class Player:
            async def start(self):
                pass

        _, preload = await asyncio.wait_for(
            _prepare_startup(Library(), Player(), preload_modules=("json", "no_such_module_here")), 2)
        assert preload is not None
        await asyncio.wait_for(preload, 2)
        _, preload = await _prepare_startup(Library(), Player())
        assert preload is None
    asyncio.run(scenario())


def test_loader_cycles_then_clears_for_progress_and_playback():
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from player_app.main import _run_loader
    from player_app.views.player import MpvController

    async def scenario():
        started, stop = asyncio.Event(), asyncio.Event()
        started.set()
        player = MpvController()
        player._command = AsyncMock()
        activity = SimpleNamespace(percent=None, fullscreen=False)
        controller = SimpleNamespace(player=player, idle_activity=activity, is_idle=True, movies=[1])
        steps = iter([(True, None), (True, 5), (True, None), (False, None)])

        async def tick(event, delay):
            state = next(steps, None)
            if state is None:
                stop.set()
            else:
                controller.is_idle, activity.percent = state

        with patch("player_app.main.is_standard_definition", return_value=True), \
                patch("player_app.main.sleep_unless_stopped", tick):
            await _run_loader(controller, stop, started)
        calls = player._command.await_args_list
        assert [c.args[2] for c in calls] == ["ass-events", "ass-events", "none", "ass-events", "none"]
        assert calls[0].args[3] != calls[1].args[3]
        assert len(calls[0].args[3].splitlines()) == 3

    asyncio.run(scenario())


def test_first_catalog_is_rendered_while_mpv_starts_and_shown_once(tmp_path):
    from player_app.main import _run_library_scan

    async def scenario():
        rendered = asyncio.Event()
        loop = asyncio.get_running_loop()

        def render(*args, **kwargs):
            loop.call_soon_threadsafe(rendered.set)
            return tmp_path / "catalog.png"

        class Player(FakeMpv):
            async def start(self):
                await asyncio.wait_for(rendered.wait(), 2)
                assert self.shown_image_path is None

        class Library(FakeLibrary):
            def cleanup_partial_files(self):
                pass

            def scan(self, *, fast=False):
                return self.movies

        player = Player()
        with patch("player_app.controllers.playback_controller.render_idle_screen", side_effect=render) as draw, \
                patch.object(player, "show_image", wraps=player.show_image) as show:
            controller, _ = await _prepare_startup(Library(), player, state_path=tmp_path / "state.json")
            await _run_library_scan(controller, asyncio.Event(), asyncio.Event(), prepared=True)
            draw.assert_called_once()
            show.assert_awaited_once_with(tmp_path / "catalog.png")

    asyncio.run(scenario())


def test_preparing_startup_skips_render_for_saved_playback(tmp_path):
    async def scenario():
        path = tmp_path / "state.json"
        path.write_text('{"movie_id": 1, "position_seconds": 55, "paused": false}')
        player = FakeMpv()
        controller = PlaybackController(FakeLibrary(), player, path)
        with patch("player_app.controllers.playback_controller.render_idle_screen") as draw:
            await controller.prepare_startup_screen()
            await controller.resume_on_startup()
            draw.assert_not_called()
            assert player.position == 55

    asyncio.run(scenario())
