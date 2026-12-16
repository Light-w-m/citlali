"""Exercise real Win32 sizing, visibility, input and resume without taking focus."""

import sys
import time
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'src'))
from citlali_pet import app
from citlali_pet.ui import win32


def verify(pet, overlay):
    user = win32.user
    x, y = pet.x + pet.width // 2, pet.y + pet.height // 2
    screen = win32.monitor_info(x, y).monitor
    width, height = screen.right - screen.left, screen.bottom - screen.top

    def place(left, h):
        assert user.SetWindowPos(overlay, None, left, screen.top, width, h, 0x0014)

    def check():
        pet.next_screen_check = 0
        pet.tick()

    pet.active_until = pet.last_tick - 1
    assert pet.frame_step() == 2
    pet.window_proc(pet.hwnd, 0x0200, 0, 0)
    assert pet.frame_step() == 1
    pet.open_chat()
    pet.chat.set_text('input', 'draft')
    pet.show_expression('wink')
    windows = [pet.hwnd, pet.chat.hwnd, pet.expression.hwnd]
    assert all(map(user.IsWindowVisible, windows))
    place(screen.left, height)
    user.ShowWindow(overlay, 4)
    # Use a transparent, click-through test window. Override only foreground
    # selection and process identity, leaving real monitor and client geometry.
    with patch.object(user, 'GetForegroundWindow', return_value=overlay):
        assert not win32.fullscreen_at(x, y)
        with patch.object(win32.os, 'getpid', return_value=-1):
            place(screen.left, height - 48)
            assert not win32.fullscreen_at(x, y)
            place(screen.right, height)
            assert not win32.fullscreen_at(x, y)
            place(screen.left, height)
            assert win32.fullscreen_at(x, y)
            for paused in (False, True):
                pet.paused = paused
                check()
                assert pet.fullscreen_hidden and not any(map(user.IsWindowVisible, windows))
                position = pet.clock.position
                frames = len(pet.qa.draw_times)
                assert pet.next_deadline() - time.perf_counter() > 0.1
                time.sleep(0.3)
                pet.tick()
                assert pet.clock.position == position and len(pet.qa.draw_times) == frames
                place(screen.left, height - 48)
                check()
                assert not pet.fullscreen_hidden and all(map(user.IsWindowVisible, windows))
                assert pet.paused == paused and abs(pet.clock.position - position) < 0.01
                assert pet.chat.text('input') == 'draft'
                time.sleep(0.04)
                pet.tick()
                assert (pet.clock.position == position) == paused
                place(screen.left, height)
    print('Verified fullscreen hide, clock suspension, resume, draft, pause and hover.')


if __name__ == '__main__':
    sys.argv += ['--qa-seconds', '30', '--qa-passive', '--qa-standing']
    win32.user.SetProcessDPIAware()
    pet = app.DesktopPet()
    pet.qa.report_path = ROOT / 'work/sources/fullscreen-qa.json'
    overlay = win32.user.CreateWindowExW(
        0x080800A0, 'STATIC', '', 0x80000000, 0, 0, 1, 1, None, None, pet.instance, None
    )
    try:
        assert overlay
        verify(pet, overlay)
    finally:
        if overlay:
            win32.user.DestroyWindow(overlay)
        win32.user.DestroyWindow(pet.hwnd)
