"""Verify offline LaTeX replies in the actual Win32 chat viewport."""

import ctypes as C
import time
from unittest.mock import patch

from PIL import Image

from chat_ui_test import ROOT, capture, pump, run_scale_test, select_message

# isort: split
from citlali_pet.ui import chat_transcript, deepseek, win32

OUTPUT = ROOT / 'work/sources/chat-latex-20261201'
MIXED = (
    r'中文开头，行内公式 $x^2+\alpha$ 后面继续中文和 ABC。'
    '\n'
    r'也可以用 \(\sqrt{x}\) 表示平方根。'
    '\n'
    r'\[\frac{\sum_{i=1}^n i}{n}=\frac{n+1}{2}\]'
    '\n公式之后的中文在下一行。'
)
WIDE = '$$' + '+'.join(f'x_{{{i}}}^{{2}}' for i in range(12)) + '$$'
CODE = '代码 `$x^2$` 和价格 $5、$10 保留原文。\n```tex\n$$x^2$$\n```'
BAD = r'缺少右括号的公式 $\frac{1}{$，后面的中文仍然可读。'


def verify_scale(pet, dpi):
    with patch.object(win32.user, 'GetDpiForWindow', return_value=dpi):
        pet.open_chat()
    chat = pet.chat
    try:
        assert chat.dpi == dpi / 96, (dpi, chat.dpi)
        win32.user.ShowWindow(chat.hwnd, 5)
        win32.user.SetForegroundWindow(chat.hwnd)
        chat.records.clear()
        chat.history.clear()
        prompt = r'这条是用户输入的原文 $x^2$。'
        with (
            patch.object(deepseek, 'load_api_key', return_value='ui-test-key'),
            patch.object(deepseek, 'ask', return_value=MIXED) as ask,
        ):
            chat.set_text('input', prompt)
            chat.send()
            deadline = time.monotonic() + 5
            while chat.busy and time.monotonic() < deadline:
                pump(pet)
            assert not chat.busy and ask.call_count == 1
        assert [record[:2] for record in chat.records] == [('user', prompt), ('assistant', MIXED)]
        chat.records.extend(
            (
                ('assistant', WIDE),
                ('assistant', CODE),
                ('assistant', BAD),
                ('assistant', '这是一条可以选中文字的普通回复。'),
            )
        )
        chat.records.extend(
            ('assistant', f'后续第 {index} 条普通回复。' * 5) for index in range(10)
        )
        chat.render_transcript()
        view = chat.transcript
        user, mixed, wide, code, invalid, plain = view.bubbles[:6]
        assert mixed['rich_layout'] is not None and len(mixed['rich_layout'].formulas) == 3
        assert wide['rich_layout'] is not None and len(wide['rich_layout'].formulas) == 1
        assert code['rich_layout'] is not None and not code['rich_layout'].formulas
        for item in (user, invalid, plain):
            assert not item.get('rich_layout'), item['text']
            view.scroll_to(item['y'])
            assert item['hwnd'] and item['hwnd'] in view.text_controls
        assert MIXED in chat.text('transcript') and WIDE in chat.text('transcript')
        assert prompt in chat.text('transcript')

        for item in (mixed, wide):
            layout = item['rich_layout']
            assert not item['hwnd']
            assert 0 < layout.height <= item['height'] - 2 * item['py']
            for x, y, formula in layout.formulas:
                assert 0 <= x < x + formula.width <= item['width'] - 2 * item['px']
                assert 0 <= y < y + formula.height <= layout.height
                left = item['x'] + item['px'] + x
                top = item['y'] + item['py'] + y
                view.scroll_to(top - 5)
                pump(pet)
                frame = capture(view.hwnd)
                top -= view.offset
                assert 0 <= top < top + formula.height <= frame.height
                pixels = frame.crop((left, top, left + formula.width, top + formula.height))
                expected = Image.frombytes(
                    'RGB', formula.preview[0], formula.preview[1], 'raw', 'BGRX'
                )
                assert expected.convert('L').getextrema()[0] < 160, (dpi, item['text'])
                assert pixels.tobytes() == expected.tobytes(), (
                    dpi,
                    'formula pixels clipped or stale',
                )

        point = select_message(view, mixed)
        assert win32.user.GetFocus() == view.hwnd
        key_state = win32.user.GetKeyState
        with (
            patch.object(chat_transcript, 'copy_text') as copy,
            patch.object(
                win32.user,
                'GetKeyState',
                side_effect=lambda key: -32768 if key == 17 else key_state(key),
            ),
        ):
            win32.user.SendMessageW(view.hwnd, 0x0100, ord('C'), 0)
            copy.assert_called_once_with(win32, view.hwnd, mixed['text'])
        assert win32.user.ClientToScreen(view.hwnd, C.byref(point))
        screen_point = (point.x & 0xFFFF) | ((point.y & 0xFFFF) << 16)
        with (
            patch.object(chat_transcript, 'copy_text') as copy,
            patch.object(win32.user, 'TrackPopupMenuEx', return_value=1) as open_menu,
        ):
            win32.user.SendMessageW(view.hwnd, 0x007B, view.hwnd, screen_point)
            open_menu.assert_called_once()
            copy.assert_called_once_with(win32, view.hwnd, mixed['text'])

        # Compare the actual scroll paint with an independent forced redraw,
        # including positions that crop the top or bottom of a formula bubble.
        offsets = [
            0,
            mixed['y'],
            mixed['y'] + mixed['height'] // 2,
            wide['y'],
            wide['y'] + wide['height'] // 2,
            code['y'],
            view.maximum,
            mixed['y'],
        ]
        for offset in offsets:
            view.scroll_to(offset)
            pump(pet)
            actual = capture(view.hwnd)
            assert win32.user.RedrawWindow(view.hwnd, None, None, 0x0185)
            pump(pet)
            clean = capture(view.hwnd)
            assert actual.tobytes() == clean.tobytes(), (dpi, offset)
            if offset == mixed['y']:
                assert len(actual.getcolors(actual.width * actual.height)) > 10
                actual.save(OUTPUT / f'chat-formulas-{dpi}-dpi.png')
        return {
            'dpi': dpi,
            'formula_bounds_and_visible_ink': 4,
            'scroll_checks': len(offsets),
            'source_copy_verified': True,
            'plain_text_keeps_native_edit': True,
        }
    finally:
        chat.close()


if __name__ == '__main__':
    run_scale_test(OUTPUT, verify_scale)
