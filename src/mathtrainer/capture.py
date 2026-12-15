"""Capture the reMarkable Screen Share window and crop it to the page.

Usage:
    python -m mathtrainer.capture --list         # show visible window titles (to set MT_WINDOW_TITLE)
    python -m mathtrainer.capture [out.png]      # capture once and save
"""
from __future__ import annotations

import ctypes
import sys
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageChops, ImageFilter

from . import config


class CaptureError(RuntimeError):
    pass


@dataclass
class Window:
    hwnd: int
    title: str
    rect: tuple[int, int, int, int]  # left, top, right, bottom (physical pixels)
    process: str = ""                # executable name, e.g. reMarkable.exe


def _dpi_aware() -> None:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor aware: rects in physical pixels
    except Exception:
        pass


def _process_name(hwnd: int) -> str:
    import win32process

    _, pid = win32process.GetWindowThreadProcessId(hwnd)
    h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf, n = ctypes.create_unicode_buffer(260), ctypes.c_ulong(260)
        ok = ctypes.windll.kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n))
        return buf.value.rsplit("\\", 1)[-1] if ok else ""
    finally:
        ctypes.windll.kernel32.CloseHandle(h)


def list_windows() -> list[Window]:
    import win32gui

    _dpi_aware()
    out: list[Window] = []

    def cb(hwnd: int, _: object) -> None:
        if win32gui.IsWindowVisible(hwnd) and not win32gui.IsIconic(hwnd):
            title = win32gui.GetWindowText(hwnd)
            if title:
                out.append(Window(hwnd, title, win32gui.GetWindowRect(hwnd), _process_name(hwnd)))

    win32gui.EnumWindows(cb, None)
    return out


def find_window(title: str | None = None, process: str | None = None) -> Window:
    """The Screen Share window: a window of the reMarkable process whose title contains WINDOW_TITLE.

    The reMarkable app also has a main (file browser) window; it is never used, so a missing share
    window is an error rather than a silent capture of the wrong thing.
    """
    title = (title or config.WINDOW_TITLE).lower()
    process = (process or config.WINDOW_PROCESS).lower()
    windows = list_windows()
    matches = [w for w in windows if title in w.title.lower()
               and (not process or w.process.lower() == process)]
    if not matches:
        app_open = any(w.process.lower() == process for w in windows)
        raise CaptureError(
            "The reMarkable app is open but no Screen Share window was found. Start Screen Share on the tablet "
            "and make sure the window is not minimised." if app_open else
            f"No Screen Share window found (looking for '{title}' in {process or 'any process'}). Open the "
            "reMarkable desktop app, start Screen Share on the tablet and keep the window un-minimised.")
    return max(matches, key=lambda w: (w.rect[2] - w.rect[0]) * (w.rect[3] - w.rect[1]))


def _grab_printwindow(w: Window) -> Image.Image | None:
    """Works even if the window is partly covered. Returns None if the app renders black via this path."""
    import win32gui
    import win32ui

    left, top, right, bottom = w.rect
    width, height = right - left, bottom - top
    hwnd_dc = win32gui.GetWindowDC(w.hwnd)
    mfc_dc = win32ui.CreateDCFromHandle(hwnd_dc)
    save_dc = mfc_dc.CreateCompatibleDC()
    bmp = win32ui.CreateBitmap()
    bmp.CreateCompatibleBitmap(mfc_dc, width, height)
    save_dc.SelectObject(bmp)
    ok = ctypes.windll.user32.PrintWindow(w.hwnd, save_dc.GetSafeHdc(), 2)  # PW_RENDERFULLCONTENT
    info, bits = bmp.GetInfo(), bmp.GetBitmapBits(True)
    img = Image.frombuffer("RGB", (info["bmWidth"], info["bmHeight"]), bits, "raw", "BGRX", 0, 1)
    win32gui.DeleteObject(bmp.GetHandle())
    save_dc.DeleteDC()
    mfc_dc.DeleteDC()
    win32gui.ReleaseDC(w.hwnd, hwnd_dc)
    if not ok or img.convert("L").getextrema()[1] < 16:  # all black: fall back to screen grab
        return None
    return img


def _grab_screen(w: Window) -> Image.Image:
    import mss

    left, top, right, bottom = w.rect
    with mss.mss() as sct:
        shot = sct.grab({"left": left, "top": top, "width": right - left, "height": bottom - top})
    return Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")


def crop_to_page(img: Image.Image, inset: tuple[int, int, int, int] | None = None) -> Image.Image:
    """Trim window chrome, then crop to the page.

    The Screen Share view shows the page as pure white (255) on an off-white app background
    (~249,246,241), so "paper" means every channel >= 253. A min-filter removes isolated white specks
    (anti-aliased text in the background) before taking the bounding box.
    """
    t, r, b, l = inset or config.CAPTURE_INSET
    img = img.crop((l, t, img.width - r, img.height - b)).convert("RGB")
    scale = max(1, min(img.size) // 500)  # work on a small copy for speed
    small = img.resize((img.width // scale, img.height // scale), Image.Resampling.BOX)
    bands = [ch.point(lambda v: 255 if v >= 253 else 0) for ch in small.split()]
    mask = ImageChops.multiply(ImageChops.multiply(bands[0], bands[1]), bands[2]).filter(ImageFilter.MinFilter(5))
    box = mask.getbbox()
    if box is None:
        return img
    box = tuple(v * scale for v in box)
    if (box[2] - box[0]) * (box[3] - box[1]) < 0.1 * img.width * img.height:  # implausibly small
        return img
    return img.crop(box)


def capture(out: Path) -> Path:
    if sys.platform != "win32":
        raise CaptureError("window capture is only implemented for Windows; upload an image instead")
    w = find_window()
    img = _grab_printwindow(w) or _grab_screen(w)
    page = crop_to_page(img)
    out.parent.mkdir(parents=True, exist_ok=True)
    page.save(out)
    return out


if __name__ == "__main__":
    if "--list" in sys.argv:
        for w in list_windows():
            print(f"{w.rect}  [{w.process}]  {w.title.encode('ascii', 'replace').decode()}")
    else:
        target = Path(sys.argv[1]) if len(sys.argv) > 1 else config.CAPTURES_DIR / "test_capture.png"
        print(f"saved {capture(target)}")
