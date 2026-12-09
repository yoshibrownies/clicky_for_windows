import threading
import time

import pytest

from clicky.pointer_snap import MAX_SNAP_HEIGHT, MAX_SNAP_WIDTH, PointerSnapper, snap_target


@pytest.mark.parametrize(
    ("point", "rect", "expected"),
    [
        ((105, 52), (100, 40, 180, 70), (140, 55)),  # a small button under the point: its centre
        ((100, 40), (100, 40, 180, 70), (140, 55)),  # on the edge still counts
        ((500, 500), (100, 40, 180, 70), None),  # the element doesn't contain the point
        ((150, 60), (0, 0, MAX_SNAP_WIDTH + 1, 50), None),  # too wide: a toolbar or a page, not a button
        ((150, 60), (0, 0, 100, MAX_SNAP_HEIGHT + 1), None),  # too tall
        ((10, 10), (10, 10, 10, 30), None),  # empty rectangle
        ((10, 10), None, None),  # nothing there
    ],
)
def test_snap_target_only_snaps_to_small_elements_that_contain_the_point(point, rect, expected):
    assert snap_target(point, rect) == expected


def test_snapper_snaps_and_falls_back_to_the_raw_point():
    rects = {(105, 52): (100, 40, 180, 70)}
    snapper = PointerSnapper(lambda x, y: rects.get((x, y)))
    assert snapper.snap(105, 52) == (140, 55)
    assert snapper.snap(1, 1) == (1, 1)


def test_a_broken_backend_never_raises_and_gives_the_raw_point():
    def broken(x, y):
        raise RuntimeError("COM exploded")

    assert PointerSnapper(broken).snap(5, 6) == (5, 6)


def test_a_slow_backend_times_out_and_gives_the_raw_point_quickly():
    release = threading.Event()
    snapper = PointerSnapper(lambda x, y: release.wait(5) and (0, 0, 10, 10), timeout_seconds=0.1)
    started = time.monotonic()
    assert snapper.snap(5, 5) == (5, 5)
    assert time.monotonic() - started < 1.0
    release.set()


def test_backend_runs_on_one_dedicated_thread_not_the_caller():
    threads = set()

    def backend(x, y):
        threads.add(threading.get_ident())
        return None

    snapper = PointerSnapper(backend)
    snapper.snap(1, 1)
    snapper.snap(2, 2)
    assert len(threads) == 1 and threading.get_ident() not in threads


def test_a_backend_that_is_still_loading_means_no_snap():
    snapper = PointerSnapper(None)  # the real backend isn't available (no comtypes, not Windows, disabled)
    assert snapper.snap(3, 4) == (3, 4)


def test_warm_up_runs_the_backends_prepare_on_the_worker_thread():
    seen = []

    class Backend:
        def prepare(self):
            seen.append(threading.get_ident())

        def __call__(self, x, y):
            return None

    snapper = PointerSnapper(Backend())
    snapper.warm_up()
    snapper.snap(1, 1)  # queued behind the prepare, so it has run by now
    assert len(seen) == 1 and seen[0] != threading.get_ident()


def test_negative_coordinates_are_real_points_on_a_monitor_left_of_the_main_one():
    snapper = PointerSnapper(lambda x, y: (-200, 10, -120, 40) if (x, y) == (-150, 20) else None)
    assert snapper.snap(-150, 20) == (-160, 25)


def test_snap_logical_point_converts_for_display_scaling_and_back():
    from clicky.pointer_snap import snap_logical_point
    from clicky.screens import ScreenGeometry

    # a 150% screen whose top-left is at logical (100, 50): UI Automation works in physical pixels
    geometry = ScreenGeometry(100, 50, 1280, 720, device_pixel_ratio=1.5)
    asked = []

    def backend(x, y):
        asked.append((x, y))
        return (x - 6, y - 3, x + 54, y + 27)  # a 60x30 physical button under the point

    snapper = PointerSnapper(backend)
    result = snap_logical_point(snapper, geometry, 300, 150)
    assert asked == [(400, 200)]  # physical point: origin + offset * ratio = (100 + 200*1.5, 50 + 100*1.5)
    assert result == (316, 158)  # button centre (424, 212) physical, back to logical: origin + offset / ratio


def test_snap_logical_point_without_scaling_is_a_plain_snap():
    from clicky.pointer_snap import snap_logical_point
    from clicky.screens import ScreenGeometry

    snapper = PointerSnapper(lambda x, y: (x - 10, y - 5, x + 10, y + 15))
    assert snap_logical_point(snapper, ScreenGeometry(0, 0, 100, 100), 40, 40) == (40, 45)
    assert snap_logical_point(None, ScreenGeometry(0, 0, 100, 100), 40, 40) == (40, 40)
