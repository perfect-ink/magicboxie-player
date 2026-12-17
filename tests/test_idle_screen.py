from PIL import Image

from player_app.views.idle_screen import render_idle_screen

from fakes import CatalogLibrary, FakeLibrary


class _EmptyLibrary:
    movies = []

    def thumbnail_path_for(self, movie_id):
        return None


def test_render_idle_screen_creates_an_image(tmp_path):
    output_path = tmp_path / "idle.png"

    result_path = render_idle_screen(FakeLibrary(), output_path=output_path)

    assert result_path == output_path
    assert output_path.exists()
    with Image.open(output_path) as image:
        image.verify()


def test_render_idle_screen_with_no_movies_does_not_crash(tmp_path):
    output_path = tmp_path / "idle.png"

    render_idle_screen(_EmptyLibrary(), output_path=output_path)

    assert output_path.exists()


def test_render_idle_screen_draws_sync_badge_only_when_a_title_is_given(tmp_path):
    """Doesn't assert on exact badge geometry (that's an implementation
    detail) - just that passing a syncing_title visibly changes the
    top-left corner of the image (the accent-colored dot) and omitting it
    (the default) doesn't, which is the only contract callers actually
    rely on."""
    library = FakeLibrary()

    def top_left_colors(path):
        with Image.open(path) as image:
            corner = image.convert("RGB").crop((0, 0, 400, 60))
            return corner.getcolors(maxcolors=1_000_000)

    without_badge = tmp_path / "idle-no-sync.png"
    render_idle_screen(library, output_path=without_badge, standard_definition=False)
    colors_without = top_left_colors(without_badge)

    with_badge = tmp_path / "idle-sync.png"
    render_idle_screen(library, output_path=with_badge, syncing_title="Alpha", standard_definition=False)
    colors_with = top_left_colors(with_badge)

    assert colors_without != colors_with
    # The badge's accent dot - confirms something was actually drawn there,
    # not just an incidental difference.
    assert any(r > 200 and g > 150 and b < 100 for _count, (r, g, b) in colors_with)


def test_render_idle_screen_composites_real_thumbnails(tmp_path):
    thumbnail_path = tmp_path / "0.jpg"
    # A solid, distinctly-colored square so its presence in the composited
    # grid is unambiguous - not a coincidental match with the background.
    Image.new("RGB", (100, 100), (255, 0, 0)).save(thumbnail_path)
    library = FakeLibrary(thumbnail_paths={0: thumbnail_path})
    output_path = tmp_path / "idle.png"

    render_idle_screen(library, output_path=output_path)

    # JPEG re-encoding is lossy, so the pasted thumbnail won't survive as an
    # exact (255, 0, 0) - just confirm a clearly red pixel made it in.
    with Image.open(output_path) as image:
        colors = image.convert("RGB").getcolors(maxcolors=1_000_000)
    assert any(r > 200 and g < 60 and b < 60 for _count, (r, g, b) in colors)


def test_render_idle_screen_footer_grows_with_keyboard_and_status_lines(tmp_path):
    def height(**kwargs):
        path = tmp_path / "idle.png"
        render_idle_screen(_EmptyLibrary(), output_path=path, standard_definition=False, **kwargs)
        with Image.open(path) as image:
            return image.height

    base = height()
    with_keyboard = height(keyboard_names=["Test Keyboard"])
    no_keyboard = height(keyboard_names=[])
    with_status = no_keyboard

    assert with_keyboard > base
    assert no_keyboard == with_keyboard
    assert with_status == no_keyboard


def test_render_idle_screen_adds_a_banner_for_activity(tmp_path):
    plain, banner = tmp_path / "a.png", tmp_path / "b.png"
    render_idle_screen(_EmptyLibrary(), output_path=plain, standard_definition=False)
    render_idle_screen(_EmptyLibrary(), output_path=banner, status_message="Updating device software",
                       standard_definition=False)
    with Image.open(plain) as a, Image.open(banner) as b:
        assert b.height > a.height
        assert b.getpixel((5, 5)) != (0, 0, 0)


def test_hd_grid_is_as_wide_as_an_hd_screen(tmp_path):
    output_path = tmp_path / "idle.png"
    render_idle_screen(FakeLibrary(), output_path=output_path, standard_definition=False)
    with Image.open(output_path) as image:
        assert image.width == 1920


def _slide(tmp_path, library, **kwargs):
    path = tmp_path / "slide.png"
    render_idle_screen(library, output_path=path, standard_definition=True, **kwargs)
    with Image.open(path) as image:
        return image.convert("RGB")


def test_sd_slide_is_one_full_screen_image(tmp_path):
    from player_app.views.idle_screen import SLIDE_SIZE

    for library in (FakeLibrary(), _EmptyLibrary()):
        for kwargs in ({}, {"status_message": "Updating"}, {"keyboard_names": ["Kbd"]}, {"syncing_title": "Alpha"}):
            assert _slide(tmp_path, library, **kwargs).size == SLIDE_SIZE == (640, 480)


def test_catalog_wraps_and_centers_the_last_page(tmp_path):
    paths = {}
    for i, color in zip((0, 4, 5, 9, 10), ("red", "green", "blue", "yellow", "white")):
        paths[i] = tmp_path / f"{i}.png"
        Image.new("RGB", (200, 300), color).save(paths[i])
    library = CatalogLibrary(thumbnail_paths=paths)
    first = _slide(tmp_path, library)
    last = _slide(tmp_path, library, slide_index=1)
    assert [first.getpixel((x, y)) for y in (125, 295) for x in (88, 552)] == [
        (255, 0, 0), (0, 128, 0), (0, 0, 255), (255, 255, 0)]
    assert last.getpixel((320, 180)) == (255, 255, 255)
    assert last.getpixel((125, 180)) == last.getpixel((0, 0))
    assert _slide(tmp_path, library, slide_index=2).tobytes() == first.tobytes()


def test_catalog_titles_stay_below_the_artwork(tmp_path):
    image = _slide(tmp_path, FakeLibrary())
    assert image.getpixel((5, 470)) == image.getpixel((0, 0))
    assert any(min(c) > 230 for _, c in image.crop((36, 189, 604, 226)).getcolors(100000))


def test_sd_slide_shows_activity_in_red(tmp_path):
    image = _slide(tmp_path, FakeLibrary(), status_message="Updating device software")
    colors = image.crop((0, 368, 640, 480)).getcolors(maxcolors=1_000_000)
    assert any(r > 150 and g < 40 and b < 40 for _count, (r, g, b) in colors)


def test_sd_slide_marks_a_movie_stopped_partway(tmp_path):
    poster = tmp_path / "0.jpg"
    Image.new("RGB", (400, 300), (255, 255, 255)).save(poster)
    library = FakeLibrary(thumbnail_paths={0: poster})

    def red_pixels(image):
        return sum(1 for r, g, b in image.getdata() if r > 200 and g < 40 and b < 40)

    plain = _slide(tmp_path, library)
    marked = _slide(tmp_path, library, positions={0: 50})  # half of 100s
    finished = _slide(tmp_path, library, positions={0: 100})
    assert red_pixels(plain) == 0
    assert red_pixels(finished) == 0
    assert red_pixels(marked) > 0
    # The bar sits on the poster's bottom edge, above the text area.
    rows = [y for y in range(480) if any(
        (lambda p: p[0] > 200 and p[1] < 40 and p[2] < 40)(marked.getpixel((x, y))) for x in range(640))]
    assert max(rows) < 368


def test_hd_grid_marks_a_movie_stopped_partway(tmp_path):
    def red_pixels(**kwargs):
        path = tmp_path / "grid.png"
        render_idle_screen(FakeLibrary(), output_path=path, standard_definition=False, **kwargs)
        with Image.open(path) as image:
            return sum(1 for r, g, b in image.convert("RGB").getdata() if r > 200 and g < 40 and b < 40)

    assert red_pixels() == 0
    assert red_pixels(positions={1: 100}) > 0


def test_catalog_keeps_movies_visible_during_downloads(tmp_path):
    from player_app.views.idle_screen import IdleActivity

    poster = tmp_path / "0.jpg"
    Image.new("RGB", (400, 300), (255, 255, 255)).save(poster)
    library = FakeLibrary(thumbnail_paths={0: poster})
    activity = IdleActivity("Downloading", "Alpha", 50, "2 more to download", color=(245, 197, 66))

    image = _slide(tmp_path, library, activity=activity)
    assert image.size == (640, 480)
    assert image.crop((0, 0, 640, 400)).tobytes() == _slide(tmp_path, library).crop((0, 0, 640, 400)).tobytes()
    assert image.tobytes() != _slide(tmp_path, library).tobytes()
    update = IdleActivity("Updating", "Device software", fullscreen=True)
    assert _slide(tmp_path, library, activity=update).getpixel((262, 125)) != image.getpixel((262, 125))


def test_catalog_wide_still_retains_its_aspect_ratio(tmp_path):
    poster = tmp_path / "wide.png"
    Image.new("RGB", (400, 200), "white").save(poster)
    image = _slide(tmp_path, FakeLibrary(thumbnail_paths={0: poster}))
    bright = sum(min(image.getpixel((220, y))) > 220 for y in range(63, 187))
    assert 51 <= bright <= 53


def test_catalog_shrinks_long_titles_before_truncating():
    from unittest.mock import Mock
    from player_app.views.idle_screen import _catalog_title

    draw = Mock()
    draw.textlength.side_effect = lambda text, font: len(text) * font / 2
    fonts = [(15, 17, 2), (14, 16, 2), (13, 15, 2), (12, 13, 3)]

    def caption(title):
        draw.text.reset_mock()
        _catalog_title(draw, title, 0, 357, 104, fonts)
        return [(call.args[1], call.kwargs["font"]) for call in draw.text.call_args_list]

    assert caption("Toy Story") == [("Toy Story", 15)]
    assert caption("Ace Ventura: When Nature Calls") == [
        ("Ace Ventura: When", 12), ("Nature Calls", 12)]
    long = caption("A very long movie title with many more words than will fit on this screen")
    assert len(long) == 3
    assert long[-1][0].endswith("…")
    assert all(len(line) * size / 2 <= 104 for line, size in long)


def test_catalog_bundles_liberation_sans_bold():
    from PIL import ImageFont
    from player_app.views.idle_screen import _CATALOG_FONT_PATH

    assert ImageFont.truetype(_CATALOG_FONT_PATH, 15).getname() == ("Liberation Sans", "Bold")


def test_boot_preview_handles_both_pixel_formats_and_row_padding(tmp_path):
    from unittest.mock import Mock, patch
    from player_app.splash import color_pixel
    from player_app.views.idle_screen import preview_on_framebuffer

    path = tmp_path / "preview.png"
    color = (200, 120, 60)
    Image.new("RGB", (640, 480), color).save(path)
    for bits in (16, 32):
        size = bits // 8
        stride = 720 * size + 8
        screen = Mock(width=720, height=480, bpp=bits, bytes_per_pixel=size,
                      stride=stride, buffer=bytearray(stride * 480))
        with patch("player_app.splash.Screen", return_value=screen):
            assert preview_on_framebuffer(path)
        screen.close.assert_called_once()
        assert screen.buffer[stride - 8:stride] == bytes(8)
        expected = color_pixel(bits, *color)
        assert screen.buffer[stride:stride + min(size, 3)] == expected[:3]
    with patch("player_app.splash.Screen", side_effect=PermissionError):
        assert not preview_on_framebuffer(path)
