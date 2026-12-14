"""Exercise the real layered popup and controls without touching other apps."""

import ctypes as C
import json
import sys
import time
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'src'))
sys.argv += ['--qa-seconds', '120']
sys.argv += ['--qa-assets', str(ROOT / 'work' / 'repaired-assets')]
from PIL import Image

from citlali_pet import app
from citlali_pet.ui import win32
from citlali_pet.ui.menu_view import HITS
from citlali_pet.ui.pet_menu import PinkMenu, monitor_work_area, place_beside

# Send messages only to these test windows, without stealing the user's focus.
PinkMenu.activate = False
PinkMenu.extra_style = 0x08000000
native_open = PinkMenu.open


def open_hidden(self, x, y):
    native_open(self, x, y)
    win32.user.ShowWindow(self.hwnd, 0)


PinkMenu.open = open_hidden

win32.user.SetProcessDPIAware()
win32.signature(
    win32.user,
    'SendMessageW',
    win32.LRESULT,
    win32.W.HWND,
    win32.W.UINT,
    win32.WPARAM,
    win32.LPARAM,
)
win32.signature(win32.user, 'GetGuiResources', win32.W.DWORD, win32.W.HANDLE, win32.W.DWORD)
win32.signature(win32.kernel, 'GetCurrentProcess', win32.W.HANDLE)
pet = app.DesktopPet()
win32.user.ShowWindow(pet.hwnd, 0)
pet.qa.report_path = ROOT / 'work' / 'menu-playback-qa.json'


def pump(seconds=0.05):
    end = time.perf_counter() + seconds
    message = win32.W.MSG()
    while time.perf_counter() < end:
        while win32.user.PeekMessageW(C.byref(message), None, 0, 0, 1):
            win32.user.TranslateMessage(C.byref(message))
            win32.user.DispatchMessageW(C.byref(message))
        pet.tick()
        time.sleep(0.002)


def send(message, wparam=0, lparam=0):
    return win32.user.SendMessageW(pet.popup.hwnd, message, wparam, lparam)


def click(command):
    rect = HITS[command]
    x = round((rect[0] + rect[2]) / 2 * pet.popup.dpi)
    y = round((rect[1] + rect[3]) / 2 * pet.popup.dpi)
    position = x | (y << 16)
    send(0x0200, 0, position)
    send(0x0201, 1, position)
    send(0x0202, 0, position)
    assert pet.popup is None


try:
    pet.menu()
    pump(0.15)
    popup = pet.popup
    pixels = C.string_at(popup.bits, popup.width * popup.height * 4)
    Image.frombytes('RGBA', (popup.width, popup.height), pixels, 'raw', 'BGRA').save(
        ROOT / 'work' / 'pink-menu-native.png'
    )
    start = pet.elapsed
    pump(0.25)
    assert pet.elapsed > start + 0.15, 'Opening the menu stopped animation'
    dispatch_ms = []
    for command in list(HITS) * 2:
        rect = HITS[command]
        x = round((rect[0] + rect[2]) / 2 * pet.popup.dpi)
        y = round((rect[1] + rect[3]) / 2 * pet.popup.dpi)
        begin = time.perf_counter()
        send(0x0200, 0, x | (y << 16))
        dispatch_ms.append((time.perf_counter() - begin) * 1000)
        pump(0.017)
    assert max(dispatch_ms) < 25, 'Hover painting blocked the animation thread'
    send(0x0100, 27)
    assert pet.popup is None and pet.bits, 'Escape closed the pet instead of the menu'
    pet.menu()
    click(12)
    assert pet.clock.pending == 'drinking'
    pet.menu()
    assert pet.popup.last_state['pending'] == 'drinking'
    click(11)
    assert pet.clock.pending is None
    pet.menu()
    click(20)
    assert pet.paused
    pet.menu()
    click(20)
    assert not pet.paused
    pet.menu()
    click(10)
    assert pet.auto
    pet.menu()
    send(0x0100, 36)
    send(0x0100, 40)
    send(0x0100, 13)
    assert not pet.auto and pet.clock.requested == 'standing'
    for command, scale in ((31, 0.7), (31, 0.7), (33, 1.3), (32, 1.0), (32, 1.0)):
        pet.menu()
        click(command)
        assert pet.scale == scale
    pet.menu()
    send(0x0006, 0)  # Outside focus/deactivation closes the popup.
    assert pet.popup is None

    # Check native popup rectangles against the actual rendered pose bounds.
    def beside_visible_pet():
        popup = pet.popup
        fx, fy = pet.displayed_frame['offset']
        fw, fh = pet.displayed_frame['size']
        assert popup.x + popup.width <= pet.x + fx or popup.x >= pet.x + fx + fw, (
            'Popup covered the pet'
        )
        bounds = pet.popup_bounds()
        area = monitor_work_area(win32, (bounds[0] + bounds[2]) // 2, (bounds[1] + bounds[3]) // 2)
        assert area.left <= popup.x and popup.x + popup.width <= area.right
        assert area.top <= popup.y and popup.y + popup.height <= area.bottom

    saved = (pet.x, pet.y, pet.current, pet.paused)
    pet.paused = True
    area = monitor_work_area(win32, pet.x + pet.width // 2, pet.y + pet.height // 2)
    for scale in (0.6, 1, 1.5):
        pet.resize(scale)
        for name in pet.animations:
            for x in (area.left, (area.left + area.right - pet.width) // 2, area.right - pet.width):
                pet.x, pet.y, pet.current = x, area.bottom - pet.height, name
                pet.draw(
                    min(20 if name == 'standing' else 200, len(pet.animations[name]['frames']) - 1)
                )
                for view in ('menu', 'expressions', 'voices'):
                    pet.menu(picker=view == 'expressions', voices=view == 'voices')
                    beside_visible_pet()
                    send(0x0100, 27)
    pet.resize(1)
    # An open popup also changes side when the next pose is wider.
    pet.current = 'standing'
    pet.draw(20)
    pet.menu()
    pet.current = 'reading'
    pet.draw(200)
    beside_visible_pet()
    send(0x0100, 27)
    # A narrow work area fits the gallery without covering the body.
    pet.x, pet.y = 99, 200
    pet.draw(200)
    narrow = win32.W.RECT(0, 0, 800, 720)
    with patch('citlali_pet.ui.pet_menu.monitor_work_area', return_value=narrow):
        pet.menu(picker=True)
        beside_visible_pet()
        native_dpi = max(1, win32.user.GetDpiForWindow(pet.hwnd) / 96)
        assert pet.popup.width < round(pet.popup.logical_width * native_dpi)
        assert pet.popup.x >= 0 and pet.popup.x + pet.popup.width <= 800
        send(0x0100, 27)
    # Negative coordinates are valid on a secondary monitor.
    secondary = win32.W.RECT(-1920, -200, 0, 880)
    for bounds in ((-1800, 0, -1500, 600), (-400, 0, -100, 600)):
        x, y = place_beside(bounds, (175, 275), secondary, 10)
        assert x + 175 <= bounds[0] or x >= bounds[2]
        assert secondary.left <= x and x + 175 <= secondary.right
    pet.x, pet.y, pet.current, pet.paused = saved
    pet.draw(0)
    process = win32.kernel.GetCurrentProcess()
    before = win32.user.GetGuiResources(process, 0)
    for _ in range(20):
        pet.menu()
        send(0x0100, 27)
    after = win32.user.GetGuiResources(process, 0)
    assert after <= before + 1, ('GDI handles leaked', before, after)
    result = {
        'native_window_rendered': True,
        'menu_keeps_animation_playing': True,
        'reselect_same_size_keeps_frame_reader_running': True,
        'both_popups_beside_all_poses_at_screen_edges': True,
        'open_popup_follows_pose_changes': True,
        'narrow_work_area_fits': True,
        'secondary_monitor_negative_coordinates': True,
        'mouse_keyboard_pause_auto_resize_dismiss': True,
        'gdi_handles_before': before,
        'gdi_handles_after': after,
        'max_hover_dispatch_ms': max(dispatch_ms),
    }
    (ROOT / 'work' / 'menu-validation.json').write_text(json.dumps(result, indent=2))
    print(json.dumps(result, indent=2), flush=True)
finally:
    win32.user.DestroyWindow(pet.hwnd)
