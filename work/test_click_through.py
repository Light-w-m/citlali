"""Use native Windows hit testing without sending clicks to the user's applications."""

import ctypes as C
import os
import sys
from ctypes import wintypes as W
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'src'))
from citlali_pet import app
from citlali_pet.ui import win32

user = win32.user
win32.signature(user, 'WindowFromPoint', W.HWND, win32.POINT)
win32.signature(user, 'GetCapture', W.HWND)


def verify(pet):
    def style():
        return user.GetWindowLongW(pet.hwnd, win32.GWL_EXSTYLE)

    original = style()
    assert not original & win32.WS_EX_TRANSPARENT
    # Locate a solid pixel visible on this monitor, away from the alpha fringe.
    frame = pet.displayed_frame
    x, y = frame['offset']
    width, height = frame['size']
    point = next(
        p
        for row in range(0, height, 8)
        for col in range(0, width, 8)
        if frame['pixels'][4 * (row * width + col) + 3] == 255
        if user.WindowFromPoint(p := win32.POINT(pet.x + x + col, pet.y + y + row)) == pet.hwnd
    )
    coords = (point.y & 0xFFFF) << 16 | (point.x & 0xFFFF)
    assert pet.window_proc(pet.hwnd, 0x0084, 0, coords) == 1
    pet.paused = True
    with patch.object(user, 'GetAsyncKeyState') as alt:
        alt.return_value = -32768
        pet.tick()
        alt.assert_called_with(win32.VK_MENU)
        assert style() == original | win32.WS_EX_TRANSPARENT
        below = user.WindowFromPoint(point)
        pid = W.DWORD()
        assert below and user.GetWindowThreadProcessId(below, C.byref(pid))
        assert pid.value != os.getpid()
        alt.return_value = 0
        pet.tick()
        assert style() == original and user.WindowFromPoint(point) == pet.hwnd
        pet.window_proc(pet.hwnd, 0x0201, 1, coords)
        assert user.GetCapture() == pet.hwnd and pet.drag_offset
        alt.return_value = -32768
        pet.tick()
        assert not user.GetCapture() and not pet.drag_offset
        assert user.WindowFromPoint(point) == below
        alt.return_value = 0
        pet.tick()
        assert style() == original and user.WindowFromPoint(point) == pet.hwnd
    print('Verified cross-process hit testing, paused toggle, capture release and restoration.')


if __name__ == '__main__':
    sys.argv += ['--qa-seconds', '30', '--qa-standing']
    user.SetProcessDPIAware()
    pet = app.DesktopPet()
    pet.qa.report_path = ROOT / 'work/sources/click-through-qa.json'
    try:
        verify(pet)
    finally:
        user.DestroyWindow(pet.hwnd)
