"""Launch the canonical desktop EXE, capture its window, and close it.

Uses PrintWindow through ctypes GDI so no MFC-dependent win32ui import is
needed. Reports window titles and pixel variance as evidence that a real UI
rendered; it does not claim OCR text verification.
"""
import ctypes
from ctypes import wintypes
import os
import subprocess
import sys
import tempfile
import time

import win32con
import win32gui
import win32process
from PIL import Image, ImageGrab, ImageStat

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXE = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else os.path.join(
    ROOT, "dist_v48", "NamasteBuddha", "NamasteBuddha.exe"
)
OUT = os.path.abspath(sys.argv[2]) if len(sys.argv) > 2 else os.path.join(
    tempfile.gettempdir(), "nb_desktop_qa.png"
)

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32
user32.GetWindowDC.argtypes = [wintypes.HWND]
user32.GetWindowDC.restype = wintypes.HDC
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
user32.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
user32.PrintWindow.restype = wintypes.BOOL
gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.SelectObject.restype = wintypes.HGDIOBJ
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.DeleteDC.argtypes = [wintypes.HDC]
gdi32.GetDIBits.argtypes = [wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT,
                           ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD), ("biWidth", ctypes.c_long), ("biHeight", ctypes.c_long),
        ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD), ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", ctypes.c_long), ("biYPelsPerMeter", ctypes.c_long),
        ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 1)]


def windows_for_pid(pid):
    found = []

    def visit(hwnd, _):
        _, window_pid = win32process.GetWindowThreadProcessId(hwnd)
        if window_pid == pid and win32gui.IsWindowVisible(hwnd):
            title = win32gui.GetWindowText(hwnd)
            rect = win32gui.GetWindowRect(hwnd)
            if title and (rect[2] - rect[0]) > 200 and (rect[3] - rect[1]) > 120:
                found.append((hwnd, title, rect))
        return True

    win32gui.EnumWindows(visit, None)
    return found


def capture(hwnd, path):
    left, top, right, bottom = win32gui.GetWindowRect(hwnd)
    width, height = right - left, bottom - top
    hdc = user32.GetWindowDC(hwnd)
    memdc = gdi32.CreateCompatibleDC(hdc)
    bitmap = gdi32.CreateCompatibleBitmap(hdc, width, height)
    old = gdi32.SelectObject(memdc, bitmap)
    user32.PrintWindow(hwnd, memdc, 2)  # PW_RENDERFULLCONTENT

    info = BITMAPINFO()
    info.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    info.bmiHeader.biWidth = width
    info.bmiHeader.biHeight = -height
    info.bmiHeader.biPlanes = 1
    info.bmiHeader.biBitCount = 32
    info.bmiHeader.biCompression = 0
    buffer = ctypes.create_string_buffer(width * height * 4)
    gdi32.GetDIBits(memdc, bitmap, 0, height, buffer, ctypes.byref(info), 0)
    image = Image.frombuffer("RGB", (width, height), buffer, "raw", "BGRX", 0, 1)
    if ImageStat.Stat(image.convert("L")).var[0] < 20:
        # Some Tk windows refuse PrintWindow in a service-like shell session.
        # Fall back to a screen-region capture after restoring the window.
        try:
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
            win32gui.SetForegroundWindow(hwnd)
            time.sleep(0.8)
            image = ImageGrab.grab(bbox=(left, top, right, bottom))
        except Exception:
            pass
    image.save(path, "PNG")

    gdi32.SelectObject(memdc, old)
    gdi32.DeleteObject(bitmap)
    gdi32.DeleteDC(memdc)
    user32.ReleaseDC(hwnd, hdc)
    return width, height


def _smoke():
    proc = subprocess.Popen([EXE], cwd=os.path.dirname(EXE))
    deadline = time.time() + 25
    windows = []
    while time.time() < deadline:
        windows = windows_for_pid(proc.pid)
        if windows:
            break
        time.sleep(0.5)
    if not windows:
        print("DESKTOP_WINDOW_FOUND=False")
        proc.terminate()
        return 1

    # The 500x350 splash screen closes during startup. Wait for the real
    # application window and always verify the handle immediately before use.
    settle = time.time() + 20
    while time.time() < settle:
        windows = windows_for_pid(proc.pid)
        large = [w for w in windows
                 if (w[2][2] - w[2][0]) * (w[2][3] - w[2][1]) > 300000]
        if large:
            windows = large
            break
        time.sleep(0.5)
    if not windows:
        print("DESKTOP_WINDOW_FOUND=False")
        proc.terminate()
        return 1
    hwnd, title, _rect = max(windows, key=lambda item: (item[2][2] - item[2][0]) * (item[2][3] - item[2][1]))
    if not win32gui.IsWindow(hwnd):
        print("DESKTOP_WINDOW_FOUND=False")
        proc.terminate()
        return 1
    width, height = capture(hwnd, OUT)
    deadline = time.time() + 20
    while True:
        if not win32gui.IsWindow(hwnd) or proc.poll() is not None:
            print("DESKTOP_WINDOW_LOST=True")
            return 1
        with Image.open(OUT) as image:
            body = image.crop((20, 50, image.width - 20, image.height - 20))
            grey = body.convert("L")
            stat = ImageStat.Stat(grey)
            variance = stat.var[0]
            extrema = grey.getextrema()
        if variance > 20 and (extrema[1] - extrema[0]) > 40:
            break
        if time.time() >= deadline:
            break
        time.sleep(0.5)
        capture(hwnd, OUT)
    rendered = variance > 20 and (extrema[1] - extrema[0]) > 40
    print("DESKTOP_WINDOW_TITLE=" + title)
    print(f"DESKTOP_WINDOW_SIZE={width}x{height}")
    print("DESKTOP_CAPTURE=" + OUT)
    print(f"DESKTOP_BODY_PIXEL_VARIANCE={variance:.1f}")
    print("DESKTOP_BODY_PIXEL_RANGE=" + str(extrema))
    print("DESKTOP_RENDERED=" + str(rendered))
    if not rendered:
        proc.terminate()
        proc.wait(timeout=5)
        return 1

    live = windows_for_pid(proc.pid)
    if live:
        win32gui.PostMessage(live[0][0], win32con.WM_CLOSE, 0, 0)
    try:
        proc.wait(timeout=8)
    except subprocess.TimeoutExpired:
        proc.terminate()
        proc.wait(timeout=5)
    print("DESKTOP_EXITED=True")
    return 0


def main():
    with tempfile.TemporaryDirectory(prefix="namaste-desktop-smoke-") as data_dir:
        previous = os.environ.get("NAMASTE_BUDDHA_DATA_DIR")
        os.environ["NAMASTE_BUDDHA_DATA_DIR"] = data_dir
        try:
            return _smoke()
        finally:
            if previous is None:
                os.environ.pop("NAMASTE_BUDDHA_DATA_DIR", None)
            else:
                os.environ["NAMASTE_BUDDHA_DATA_DIR"] = previous


if __name__ == "__main__":
    sys.exit(main())
