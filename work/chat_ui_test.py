"""Shared Win32 viewport capture and offline chat test harness."""

import ctypes as C
import json
import sys
import time
from pathlib import Path
from unittest.mock import patch

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'src'))

from citlali_pet import app
from citlali_pet.ui import deepseek, win32


def configure_capture():
    win32.signature(
        win32.user, 'ClientToScreen', win32.W.BOOL, win32.W.HWND, C.POINTER(win32.W.POINT)
    )
    win32.signature(
        win32.gdi,
        'BitBlt',
        win32.W.BOOL,
        win32.W.HDC,
        win32.C.c_int,
        win32.C.c_int,
        win32.C.c_int,
        win32.C.c_int,
        win32.W.HDC,
        win32.C.c_int,
        win32.C.c_int,
        win32.W.DWORD,
    )
    win32.signature(
        win32.gdi,
        'CreateCompatibleBitmap',
        win32.W.HBITMAP,
        win32.W.HDC,
        win32.C.c_int,
        win32.C.c_int,
    )
    win32.signature(
        win32.gdi,
        'GetDIBits',
        win32.C.c_int,
        win32.W.HDC,
        win32.W.HBITMAP,
        win32.W.UINT,
        win32.W.UINT,
        win32.C.c_void_p,
        win32.C.POINTER(win32.BITMAPINFO),
        win32.W.UINT,
    )


def capture(hwnd):
    """Read this test window's pixels, including its otherwise native text children."""
    rect = win32.W.RECT()
    assert win32.user.GetClientRect(hwnd, C.byref(rect))
    window_dc = win32.user.GetDC(hwnd)
    memory_dc = win32.gdi.CreateCompatibleDC(window_dc)
    bitmap = win32.gdi.CreateCompatibleBitmap(window_dc, rect.right, rect.bottom)
    old_bitmap = win32.gdi.SelectObject(memory_dc, bitmap)
    try:
        assert win32.gdi.BitBlt(
            memory_dc, 0, 0, rect.right, rect.bottom, window_dc, 0, 0, 0x00CC0020
        )
        win32.gdi.SelectObject(memory_dc, old_bitmap)
        info = win32.BITMAPINFO()
        info.bmiHeader.biSize = C.sizeof(win32.BITMAPINFOHEADER)
        info.bmiHeader.biWidth, info.bmiHeader.biHeight = rect.right, -rect.bottom
        info.bmiHeader.biPlanes, info.bmiHeader.biBitCount = 1, 32
        pixels = C.create_string_buffer(rect.right * rect.bottom * 4)
        assert (
            win32.gdi.GetDIBits(memory_dc, bitmap, 0, rect.bottom, pixels, C.byref(info), 0)
            == rect.bottom
        )
        return Image.frombytes('RGB', (rect.right, rect.bottom), pixels.raw, 'raw', 'BGRX')
    finally:
        win32.gdi.SelectObject(memory_dc, old_bitmap)
        win32.gdi.DeleteObject(bitmap)
        win32.gdi.DeleteDC(memory_dc)
        win32.user.ReleaseDC(hwnd, window_dc)


def pump(pet, seconds=0.04):
    deadline = time.monotonic() + seconds
    message = win32.W.MSG()
    while time.monotonic() < deadline:
        while win32.user.PeekMessageW(C.byref(message), None, 0, 0, 1):
            assert message.message != 0x0012, 'Chat unexpectedly closed the pet'
            if pet.chat and pet.chat.dialog_key(message):
                continue
            win32.user.TranslateMessage(C.byref(message))
            win32.user.DispatchMessageW(C.byref(message))
        pet.tick()
        time.sleep(0.001)


def select_message(view, item):
    view.scroll_to(item['y'] - round(6 * view.chat.dpi))
    x = item['x'] + item['px'] + 2
    y = item['y'] - view.offset + item['py'] + 2
    win32.user.SendMessageW(view.hwnd, 0x0201, 1, x | (y << 16))
    win32.user.SendMessageW(view.hwnd, 0x0202, 0, x | (y << 16))
    return win32.W.POINT(x, y)


def run_ui_test(output, verify):
    output.mkdir(parents=True, exist_ok=True)
    win32.user.SetProcessDPIAware()
    configure_capture()
    errors = []
    argv = [*sys.argv, '--qa-seconds', '120', '--qa-assets', str(ROOT / 'work/repaired-assets')]
    with (
        patch.object(sys, 'argv', argv),
        patch.object(sys, 'unraisablehook', lambda error: errors.append(repr(error.exc_value))),
        patch.object(
            deepseek, 'post_chat', side_effect=AssertionError('QA must stay offline')
        ) as network,
    ):
        pet = app.DesktopPet()
        try:
            win32.user.ShowWindow(pet.hwnd, 0)
            pet.qa.report_path = output / 'ui-playback.json'
            report = verify(pet)
        finally:
            if pet.chat:
                pet.chat.close()
            win32.user.DestroyWindow(pet.hwnd)
        network.assert_not_called()
        assert not errors, errors
    report.update(network_calls=0, native_callback_errors=errors)
    (output / 'ui-validation.json').write_text(
        json.dumps(report, indent=2) + '\n', encoding='utf-8'
    )
    print(json.dumps(report, indent=2))


def run_scale_test(output, verify_scale):
    def verify(pet):
        return {'scales': [verify_scale(pet, dpi) for dpi in (96, 144)]}

    run_ui_test(output, verify)
