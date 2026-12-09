"""Nudge the buddy's point onto the control the model meant (pure Python apart from the optional Windows backend).

The model points at screenshot pixels, which can be a few pixels off a small button. Windows UI Automation can say
which control sits under a screen point: if it is small (a button, a checkbox, a tab) and contains the point, the
point moves to its centre. Only the control's bounding rectangle is read, never its name or text. Anything else
(no backend, a slow or failing call, a big element, Clicky's own window) leaves the raw point alone, and `snap`
never raises. The Windows call runs on one dedicated thread and is given a hard time limit, so a hung app can't
stall an answer.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, TimeoutError

logger = logging.getLogger(__name__)

MAX_SNAP_WIDTH = 200
MAX_SNAP_HEIGHT = 80
SNAP_TIMEOUT_SECONDS = 0.3
Rect = tuple[int, int, int, int]  # left, top, right, bottom in screen pixels


def snap_target(point: tuple[int, int], rect: Rect | None) -> tuple[int, int] | None:
    """The centre of `rect` if it is small and contains `point`, else None."""
    if rect is None:
        return None
    left, top, right, bottom = rect
    width, height = right - left, bottom - top
    if width <= 0 or height <= 0 or width > MAX_SNAP_WIDTH or height > MAX_SNAP_HEIGHT:
        return None
    if not (left <= point[0] <= right and top <= point[1] <= bottom):
        return None
    return (left + right) // 2, (top + bottom) // 2


class PointerSnapper:
    """`snap(x, y)` gives the snapped point or the raw one. `element_rect_at(x, y)` is the backend: a bounding
    rectangle or None. It runs on a single worker thread (COM wants one thread to live on)."""

    def __init__(
        self,
        element_rect_at: Callable[[int, int], Rect | None] | None,
        timeout_seconds: float = SNAP_TIMEOUT_SECONDS,
    ) -> None:
        self._element_rect_at = element_rect_at
        self._timeout = timeout_seconds
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="clicky-snap")

    def warm_up(self) -> None:
        """Run the first (slow, one-time) setup of the backend off the caller's thread."""
        prepare = getattr(self._element_rect_at, "prepare", None)
        if prepare is not None:
            self._worker.submit(self._safe_prepare, prepare)

    def snap(self, x: int, y: int) -> tuple[int, int]:
        if self._element_rect_at is None:
            return x, y
        try:
            rect = self._worker.submit(self._safe_lookup, x, y).result(timeout=self._timeout)
        except TimeoutError:
            logger.info("Pointer snap timed out; using the raw point")
            return x, y
        except Exception:
            return x, y
        return snap_target((x, y), rect) or (x, y)

    @staticmethod
    def _safe_prepare(prepare: Callable[[], None]) -> None:
        try:
            prepare()
        except Exception as setup_error:
            logger.info("Pointer snap setup failed: %s", setup_error)

    def _safe_lookup(self, x: int, y: int) -> Rect | None:
        try:
            return self._element_rect_at(x, y) if self._element_rect_at else None
        except Exception as lookup_error:
            logger.info("Pointer snap lookup failed: %s", lookup_error)
            return None

    def close(self) -> None:
        self._worker.shutdown(wait=False, cancel_futures=True)


def snap_logical_point(snapper: PointerSnapper | None, geometry, x: int, y: int) -> tuple[int, int]:
    """Snap a point given in Qt logical coordinates on the monitor `geometry`. UI Automation speaks physical
    pixels (a monitor's top-left is the same in both; offsets from it scale by the display ratio)."""
    if snapper is None:
        return x, y
    ratio = geometry.device_pixel_ratio or 1.0
    physical_x = round(geometry.x + (x - geometry.x) * ratio)
    physical_y = round(geometry.y + (y - geometry.y) * ratio)
    snapped_x, snapped_y = snapper.snap(physical_x, physical_y)
    if (snapped_x, snapped_y) == (physical_x, physical_y):
        return x, y
    return round(geometry.x + (snapped_x - geometry.x) / ratio), round(geometry.y + (snapped_y - geometry.y) / ratio)


class WindowsElementRects:
    """Windows UI Automation through comtypes: `prepare()` does the slow one-time setup, calling it gives the
    bounding rectangle of the control under a screen point (never its name or text), or None for Clicky's own
    windows. Both run on the snapper's worker thread."""

    def __init__(self) -> None:
        self._automation = None

    def prepare(self) -> None:
        import comtypes.client

        comtypes.client.GetModule("UIAutomationCore.dll")  # generates the wrapper once (seconds the first time)
        from comtypes.gen import UIAutomationClient

        self._automation = comtypes.client.CreateObject(
            UIAutomationClient.CUIAutomation, interface=UIAutomationClient.IUIAutomation
        )

    def __call__(self, x: int, y: int) -> Rect | None:
        if self._automation is None:
            self.prepare()
        from ctypes import wintypes

        element = self._automation.ElementFromPoint(wintypes.POINT(x, y))
        if element is None or element.CurrentProcessId == os.getpid():
            return None
        rectangle = element.CurrentBoundingRectangle
        return int(rectangle.left), int(rectangle.top), int(rectangle.right), int(rectangle.bottom)


def windows_element_rect_backend() -> Callable[[int, int], Rect | None] | None:
    """The Windows backend, or None (not Windows, comtypes missing, or CLICKY_POINTER_SNAP=0)."""
    if os.name != "nt" or os.environ.get("CLICKY_POINTER_SNAP", "1").strip() == "0":
        return None
    try:
        import comtypes  # noqa: F401
    except ImportError:
        logger.info("comtypes isn't installed: the buddy points at the raw coordinates")
        return None
    return WindowsElementRects()
