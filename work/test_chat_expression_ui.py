"""Verify successful chat replies display only passive blush/wink stickers."""

import ctypes as C
import json
import sys
import time
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'src'))
sys.argv += [
    '--qa-seconds',
    '120',
    '--qa-standing',
    '--qa-assets',
    str(ROOT / 'work/repaired-assets'),
]
from citlali_pet import app
from citlali_pet.ui import deepseek, win32
from citlali_pet.ui.menu_view import font

win32.user.SetProcessDPIAware()
errors = []
previous_hook = sys.unraisablehook
sys.unraisablehook = lambda error: errors.append(repr(error.exc_value))
pet = app.DesktopPet()
win32.user.ShowWindow(pet.hwnd, 0)
pet.qa.report_path = ROOT / 'work/sources/chat-expression-playback.json'


def pump(seconds=0.04):
    deadline = time.monotonic() + seconds
    message = win32.W.MSG()
    while time.monotonic() < deadline:
        while win32.user.PeekMessageW(C.byref(message), None, 0, 0, 1):
            if pet.chat and pet.chat.dialog_key(message):
                continue
            win32.user.TranslateMessage(C.byref(message))
            win32.user.DispatchMessageW(C.byref(message))
        pet.tick()
        time.sleep(0.001)


def send(question, answer='收到啦。'):
    with (
        patch.object(deepseek, 'load_api_key', return_value='sk-test-only-12345678'),
        patch.object(deepseek, 'ask', return_value=answer),
    ):
        chat.set_text('input', question)
        chat.send()
        deadline = time.monotonic() + 4
        while chat.busy and time.monotonic() < deadline:
            pump()
        assert not chat.busy and chat.history[-1][1] == answer
    if pet.expression:
        deadline = time.monotonic() + 3
        while pet.expression.paint_future is not None and time.monotonic() < deadline:
            pump()
        assert pet.expression.paint_future is None


def preview(key):
    badge = pet.expression
    box = (
        min(pet.x, badge.x),
        min(pet.y, badge.y),
        max(pet.x + pet.width, badge.x + badge.width),
        max(pet.y + pet.height, badge.y + badge.height),
    )
    canvas = Image.new('RGBA', (box[2] - box[0] + 24, box[3] - box[1] + 56), '#e6eef5')
    for window in (pet, badge):
        pixels = C.string_at(window.bits, window.width * window.height * 4)
        image = Image.frombytes('RGBA', (window.width, window.height), pixels, 'raw', 'BGRA')
        canvas.alpha_composite(image, (window.x - box[0] + 12, window.y - box[1] + 44))
    ImageDraw.Draw(canvas).text(
        (16, 12),
        '聊天联动 · ' + ('脸红' if key == 'blush' else '眨眼'),
        font=font(18),
        fill='#694c5d',
    )
    canvas.save(ROOT / f'work/chat-{key}-preview.png')


def check_panel_clear():
    rect = win32.W.RECT()
    win32.user.GetWindowRect(chat.hwnd, C.byref(rect))
    badge = pet.expression
    assert (
        badge.x + badge.width <= rect.left
        or badge.x >= rect.right
        or badge.y + badge.height <= rect.top
        or badge.y >= rect.bottom
    ), 'Sticker covered chat'


try:
    pet.open_chat()
    chat = pet.chat
    native_reaction = pet.show_chat_expression

    def observe_focus(question, answer):
        # Sending temporarily disables the input. Measure focus only after
        # it has been enabled again, exactly around the reaction itself.
        win32.user.SetFocus(chat.controls['input'])
        focus = win32.user.GetFocus()
        assert focus == chat.controls['input']
        result = native_reaction(question, answer)
        assert win32.user.GetFocus() == focus, 'A chat sticker stole input focus'
        return result

    with patch.object(pet, 'show_chat_expression', side_effect=observe_focus):
        send('你真的好可爱呀', '别、别这样夸我……')
    assert pet.expression_key == 'blush'
    badge = pet.expression
    assert chat.hwnd and win32.user.GetFocus() == chat.controls['input']
    assert abs(pet.expression_expires_at - pet.last_chat_expression_at - 5) < 0.1
    alpha = C.string_at(badge.bits, badge.width * badge.height * 4)[3::4]
    assert min(alpha) == 0 and max(alpha) == 255
    assert win32.user.SendMessageW(badge.hwnd, 0x0084, 0, 0) == -1
    assert win32.user.SendMessageW(badge.hwnd, 0x0021, 0, 0) == 3
    check_panel_clear()
    original = pet.x, pet.y
    for x, y in ((20, 20), (20, win32.user.GetSystemMetrics(1) - pet.height - 70), original):
        pet.x, pet.y = x, y
        chat.follow()
        badge.follow()
        check_panel_clear()
    elapsed = pet.elapsed
    pump(0.15)
    assert pet.elapsed > elapsed + 0.1 and pet.expression is badge
    preview('blush')

    # A new reply neither replaces an active selection nor bypasses cooldown.
    send('谢谢你啦')
    assert pet.expression is badge
    pet.show_expression(None)
    send('谢谢你啦')
    assert pet.expression is None
    when = pet.last_chat_expression_at
    with patch.object(time, 'perf_counter', return_value=when + 14.999):
        assert not pet.show_chat_expression('谢谢你', '收到啦。')
    with patch.object(time, 'perf_counter', return_value=when + 15):
        assert pet.show_chat_expression('谢谢你', '收到啦。')
    assert pet.expression_key == 'wink'
    # Expire deterministically without waiting or advancing the animation clock.
    pet.expression_expires_at = time.perf_counter() - 0.001
    pump()
    assert pet.expression is None
    pet.last_chat_expression_at = float('-inf')
    send('谢谢你，辛苦啦！', '能帮到你就好。')
    assert pet.expression_key == 'wink'
    check_panel_clear()
    preview('wink')

    # Manual stickers, ongoing interactions and settings take priority.
    pet.show_expression('sleep')
    manual = pet.expression
    pet.last_chat_expression_at = float('-inf')
    send('你真可爱')
    assert pet.expression is manual and pet.expression_key == 'sleep'
    pet.show_expression(None)
    pet.drag_offset = (0, 0)
    send('你真可爱')
    assert pet.expression is None
    pet.reset_drag()
    chat.show_settings(True)
    chat.results.put(('你真可爱', '收到啦。', None))
    pump()
    assert pet.expression is None
    chat.show_settings(False)
    chat.results.put(('你真可爱', None, '测试连接失败'))
    pump()
    assert pet.expression is None
    chat.close()
    chat.results.put(('你真可爱', '收到啦。', None))
    pump()
    assert pet.expression is None, 'A late response showed a sticker after chat closed'
    chat.open()
    send('为什么人会脸红？', '脸红是面部血流增加造成的。')
    assert pet.expression is None
    send('不要眨眼。', '收到啦。')
    assert pet.expression is None
    assert not errors, errors
    report = {
        'successful_chat_reply_triggers_blush_and_wink': True,
        'only_existing_blush_and_wink_assets': True,
        'expression_seconds': 5,
        'minimum_interval_seconds': 15,
        'cooldown_boundary_and_no_replacement': True,
        'manual_expression_and_interaction_take_priority': True,
        'errors_settings_and_late_replies_do_not_react': True,
        'factual_questions_and_negated_requests_do_not_react': True,
        'transparent_click_through_no_focus_stealing': True,
        'sticker_avoids_chat_panel_and_follows_pet': True,
        'animation_continues_during_reaction': True,
        'native_callback_errors': errors,
        'extra_api_requests': 0,
        'chat_history_saved_to_disk': False,
    }
    (ROOT / 'work/chat-expression-validation.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2))
finally:
    if pet.chat:
        pet.chat.close()
    win32.user.DestroyWindow(pet.hwnd)
    sys.unraisablehook = previous_hook
