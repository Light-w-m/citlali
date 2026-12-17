"""Simulate a day at the desktop with real passive windows and no speaker output."""

import ctypes as C
import importlib
import sys
import time
import types
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'src'))
if '--packaged' in sys.argv:
    from PyInstaller.archive.readers import CArchiveReader

    archive = CArchiveReader(str(ROOT / 'work/dist/Citlali.exe'))
    embedded = archive.open_embedded_archive(
        next(n for n, v in archive.toc.items() if v[-1] == 'z')
    )
    for name in ('animation.playback', 'ui.win32', 'ui.daily_routine', 'ui.expressions', 'app'):
        fullname = 'citlali_pet.' + name
        parent, _, attr = fullname.rpartition('.')
        module = types.ModuleType(fullname)
        module.__package__ = parent
        sys.modules[fullname] = module
        setattr(importlib.import_module(parent), attr, module)
        exec(embedded.extract(fullname), module.__dict__)

from citlali_pet import app
from citlali_pet.ui import win32

sys.argv += [
    '--qa-seconds',
    '60',
    '--qa-standing',
    '--qa-assets',
    str(ROOT / 'work/repaired-assets'),
]
user = win32.user
user.SetProcessDPIAware()
win32.signature(
    user, 'SendMessageW', win32.LRESULT, win32.W.HWND, win32.W.UINT, win32.WPARAM, win32.LPARAM
)
assert win32.idle_seconds() >= 0
pet = app.DesktopPet()
user.ShowWindow(pet.hwnd, 0)
pet.qa.report_path = ROOT / 'work/sources/daily-greetings-qa.json'


def sample(hour, idle, offset=0):
    now = time.perf_counter() + offset
    clock = types.SimpleNamespace(localtime=lambda: types.SimpleNamespace(tm_hour=hour))
    with patch.object(app, 'time', clock), patch.object(win32, 'idle_seconds', return_value=idle):
        pet.next_daily_check = float('-inf')
        pet.check_daily(now)
    pet.next_daily_check = float('inf')


def check_card(key):
    badge = pet.expression
    assert isinstance(badge, app.GreetingBadge) and badge.key == key
    message = win32.W.MSG()
    deadline = time.perf_counter() + 2
    while badge.paint_future and time.perf_counter() < deadline:
        while user.PeekMessageW(C.byref(message), None, 0, 0, 1):
            user.DispatchMessageW(C.byref(message))
        time.sleep(0.002)
    assert badge.paint_future is None
    assert user.SendMessageW(badge.hwnd, 0x0084, 0, 0) == -1
    assert user.GetWindowLongW(badge.hwnd, win32.GWL_EXSTYLE) & 0x08000020 == 0x08000020
    alpha = C.string_at(badge.bits, badge.width * badge.height * 4)[3::4]
    assert min(alpha) == 0 and max(alpha) == 255
    left, top, right, _ = pet.popup_bounds()
    assert badge.y + badge.height <= top or badge.x >= right or badge.x + badge.width <= left
    assert 2.9 < pet.expression_expires_at - time.perf_counter() <= 5


try:
    with patch.object(pet.voice_player, 'play', return_value=True) as play:
        pet.voice_player.configure(volume=60, muted=False)
        pet.switch('standing', True)
        sample(22, 0)
        daytime = pet.clock.hold
        sample(23, 1)
        check_card('sleep')
        assert pet.clock.hold == 3 * daytime
        pet.expression_expires_at = time.perf_counter() - 0.1
        pet.tick()
        assert pet.expression is None
        for _ in range(120):
            pet.update_automatic_voice(1, quiet=pet.daily.quiet)
        play.assert_not_called()
        assert pet.play_voice(pet.voices.records[0]['id'])
        play.assert_called_once()
        sample(7, 0)
        check_card('wake')
        assert pet.clock.hold == daytime
        pet.dismiss_greeting()
        pet.daily.reset_presence()
        sample(12, 0, -1210)
        sample(12, 1205, -5)
        assert pet.daily.quiet and pet.expression is None
        sample(12, 0)
        check_card('hello')
        assert not pet.daily.quiet
        pet.set_hidden(True)
        assert pet.expression is None
        pet.set_hidden(False)
        sample(12, 0, 7200)
        assert pet.expression is None
        play.assert_called_once()
    print('Verified night, morning, welcome, manual audio, click-through, expiry and fullscreen.')
finally:
    user.DestroyWindow(pet.hwnd)
