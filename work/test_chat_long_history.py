"""Reproduce long-history scrolling through the pet's actual Win32 controls."""

import ctypes as C
import json
import sys
import time
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'src'))
sys.argv += ['--qa-seconds', '120', '--qa-assets', str(ROOT / 'work/repaired-assets')]
from citlali_pet import app
from citlali_pet.ui import deepseek, win32
from citlali_pet.ui.chat_transcript import SCROLLINFO

errors = []
old_hook = sys.unraisablehook
sys.unraisablehook = lambda error: errors.append(repr(error.exc_value))
win32.user.SetProcessDPIAware()
pet = app.DesktopPet()
win32.user.ShowWindow(pet.hwnd, 0)
pet.qa.report_path = ROOT / 'work/sources/long-history-playback.json'


def pump(seconds=0.025):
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


def point(hwnd):
    rect = win32.W.RECT()
    win32.user.GetWindowRect(hwnd, C.byref(rect))
    x, y = (rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2
    return (x & 0xFFFF) | ((y & 0xFFFF) << 16)


def wheel(hwnd, delta, position, queued=True):
    wparam = (delta & 0xFFFF) << 16
    fn = win32.user.PostMessageW if queued else win32.user.SendMessageW
    fn(hwnd, 0x020A, wparam, position)
    if queued:
        pump()


try:
    pet.open_chat()
    chat = pet.chat
    pump()
    contexts = []

    def reply(question, history):
        contexts.append(list(history))
        return '回复：' + question

    # Exercise the real send/poll path beyond the former 20-message UI cap.
    with (
        patch.object(deepseek, 'load_api_key', return_value='sk-test-only-12345678'),
        patch.object(deepseek, 'ask', side_effect=reply),
    ):
        for index in range(16):
            chat.set_text('input', f'第 {index:02d} 个问题')
            chat.send()
            deadline = time.monotonic() + 3
            while chat.busy and time.monotonic() < deadline:
                pump()
            assert not chat.busy
    assert len(chat.records) == 32 and chat.records[0][1] == '第 00 个问题'
    assert len(chat.transcript.bubbles) == 32
    assert len(chat.history) == 8 and max(map(len, contexts)) == 8

    # Hundreds of messages produce a scrollbar range above the 16-bit boundary.
    chat.records = [
        (
            'user' if index % 2 == 0 else 'assistant',
            f'MESSAGE_{index:03d}\n' + ('长会话原生滚动 😀，逐条保留之前发送和收到的文字。' * 5),
        )
        for index in range(600)
    ]
    chat.render_transcript()
    view = chat.transcript
    assert len(view.bubbles) == len(chat.records) == 600
    accessible = chat.text('transcript')
    assert 'MESSAGE_000' in accessible and 'MESSAGE_599' in accessible, (
        len(accessible),
        accessible[:30],
        accessible[-150:],
    )
    info = SCROLLINFO(C.sizeof(SCROLLINFO), 0x07)
    assert win32.user.GetScrollInfo(view.hwnd, 1, C.byref(info))
    assert info.nMax > 65535 and info.nPos == view.maximum
    assert view.bubbles[-1] in view.visible_bubbles()
    assert len(view.text_controls) <= len(view.visible_bubbles()) + 1

    # The focused input receives wheel messages while the pointer is over history.
    win32.user.SetFocus(chat.controls['input'])
    assert win32.user.GetFocus() == chat.controls['input']
    over_history, over_input = point(view.hwnd), point(chat.controls['input'])
    start = view.offset
    wheel(chat.controls['input'], 120, over_history)
    assert view.offset < start, 'Input focus swallowed a wheel over history'
    wheel(chat.controls['input'], -120, over_history)
    assert view.offset == start
    wheel(chat.controls['input'], 120, over_history, queued=False)
    assert view.offset < start, 'Directly delivered input wheel was swallowed'
    start = view.offset
    wheel(chat.controls['input'], -120, over_input)
    assert view.offset == start, 'Wheel over the input moved the conversation'
    chat.show_settings(True)
    wheel(chat.controls['key'], 120, over_history)
    assert view.offset == start, 'Hidden conversation scrolled from settings'
    chat.show_settings(False)

    # Fine-resolution wheel deltas must accumulate instead of being discarded.
    view.scroll_to(view.maximum // 2)
    start = view.offset
    for _ in range(3):
        wheel(chat.controls['input'], 30, over_history)
        assert view.offset == start
    wheel(chat.controls['input'], 30, over_history)
    assert view.offset < start

    win32.user.SendMessageW(view.hwnd, 0x0115, 6, 0)
    assert view.offset == 0 and view.bubbles[0] in view.visible_bubbles()
    first = view.bubbles[0]
    first_hwnd = first['hwnd']
    win32.user.SetFocus(first_hwnd)
    win32.user.SendMessageW(first_hwnd, 0x00B1, 0, 11)
    win32.user.SendMessageW(view.hwnd, 0x0115, 7, 0)
    assert view.offset == view.maximum and view.bubbles[-1] in view.visible_bubbles()
    selection_start, selection_end = win32.W.DWORD(), win32.W.DWORD()
    win32.user.SendMessageW(
        first_hwnd, 0x00B0, C.addressof(selection_start), C.addressof(selection_end)
    )
    assert (selection_start.value, selection_end.value) == (0, 11)
    assert win32.user.GetFocus() == first_hwnd, 'Scrolling destroyed selected text'
    win32.user.SendMessageW(view.hwnd, 0x0115, 6, 0)
    assert first['hwnd'] == first_hwnd
    win32.user.SendMessageW(
        first_hwnd, 0x00B0, C.addressof(selection_start), C.addressof(selection_end)
    )
    assert (selection_start.value, selection_end.value) == (0, 11)

    maximum_controls = 0
    started = time.perf_counter()
    for index in range(150):
        view.scroll_to(round(view.maximum * ((index * 37) % 149) / 148))
        visible = view.visible_bubbles()
        maximum_controls = max(maximum_controls, len(view.text_controls))
        assert len(view.text_controls) <= len(visible) + 1
        assert all(item['hwnd'] for item in visible)
    scroll_seconds = time.perf_counter() - started
    view.scroll_to(view.maximum // 3)
    start = view.offset
    chat.records.append(('assistant', '新回复保留正在阅读的位置。'))
    chat.render_transcript()
    assert view.offset == start
    assert first['hwnd'] == first_hwnd and win32.user.GetFocus() == first_hwnd
    win32.user.SendMessageW(
        first_hwnd, 0x00B0, C.addressof(selection_start), C.addressof(selection_end)
    )
    assert (selection_start.value, selection_end.value) == (0, 11)
    win32.user.SetFocus(chat.controls['input'])
    chat.records.append(('user', '发送新消息时回到最新位置。'))
    chat.render_transcript()
    assert view.offset == view.maximum
    assert len(view.bubbles) == 602
    chat.close()
    chat.open()
    pump()
    assert len(chat.records) == len(chat.transcript.bubbles) == 602
    assert 'MESSAGE_000' in chat.text('transcript')
    chat.invoke(chat.CLEAR)
    assert not chat.records and not chat.history and len(chat.transcript.bubbles) == 1
    pump()
    assert not errors, errors
    report = {
        'real_send_receive_messages_retained': 32,
        'display_history_messages_tested': 602,
        'earliest_and_latest_messages_reachable': True,
        'api_context_still_limited_to_pairs': 8,
        'native_scroll_range': info.nMax,
        'focused_input_wheel_over_history': True,
        'direct_and_queued_wheel_delivery': True,
        'fine_wheel_delta_accumulation': True,
        'wheel_over_input_or_settings_does_not_scroll_history': True,
        'focused_text_selection_survives_scroll': True,
        'native_text_controls_follow_visible_messages': True,
        'maximum_text_controls_during_150_scrolls': maximum_controls,
        'scroll_seconds': round(scroll_seconds, 3),
        'incoming_reply_preserves_reading_position': True,
        'new_user_message_returns_to_latest': True,
        'close_reopen_and_clear': True,
        'native_callback_errors': errors,
    }
    (ROOT / 'work/chat-long-history-validation.json').write_text(
        json.dumps(report, indent=2) + '\n'
    )
    print(json.dumps(report, indent=2))
finally:
    if pet.chat:
        pet.chat.close()
    win32.user.DestroyWindow(pet.hwnd)
    sys.unraisablehook = old_hook
