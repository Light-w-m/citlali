"""Exercise formatted replies in the Win32 chat, without API requests."""
import ctypes as C
import json
import sys
import time
from unittest.mock import patch

from test_chat_latex_ui import ROOT, app, capture, configure_capture, pump, select_message
from citlali_pet.ui import chat_transcript, deepseek


OUTPUT = ROOT / 'work/sources/chat-markdown-20261202'
SNAPSHOT = (
    '- 能直接做频域/时域分析：\n'
    '  `bode(G)`、`step(G)`、`margin(G)`、`pole(G)`、`feedback(G,1)`。\n'
    '- 能和其他 `tf` 对象做代数运算。\n\n'
    '**核心区别： **\n\n'
    '| 方面 | `B=[8;6;1;5]` | `G=tf(...)` |\n'
    '|---|---|---|\n'
    '| 数据类型 | double 列向量 | `tf` 对象 |'
)
TABLE = (
    '| 参数 | ' + '题' * 16 + ' | 说明 |\n|---|---|---|\n'
    '| 增益 | ' + '测' * 30 + ' | 保留完整文字 |\n'
    '| 类型 | 连续 | 支持单位 |'
)
CODE = '下面是代码：\n\n```tex\n$$x^2$$\n**这里保留星号**\n```'
MIXED = '### 混排\n\n中文 **粗体** 与 `tf`，然后是 $x^2$。\n\n' + r'\[\frac{1}{2}\]'
PLAIN = '普通中文回复，仍然支持选中文字。'
QUESTION = '用户原始内容 **不要解析** 和 `tf`。'


def text_for(layout, style=None):
    return ''.join(value for _, _, value, kind in layout.text if style is None or kind == style)


def assert_content_box(item):
    layout = item['rich_layout']
    width = item['width'] - 2 * item['px']
    assert 0 < layout.width <= width
    assert 0 < layout.height <= item['height'] - 2 * item['py']
    for x, baseline, _, _ in layout.text:
        assert 0 <= x < width and 0 < baseline <= layout.height, (x, baseline)
    for x, y, box_width, box_height, _ in layout.boxes:
        assert 0 <= x < x + box_width <= width, (x, box_width, width)
        assert 0 <= y < y + box_height <= layout.height, (y, box_height, layout.height)
    for x, y, formula in layout.formulas:
        assert 0 <= x < x + formula.width <= width
        assert 0 <= y < y + formula.height <= layout.height


def assert_copy(view, item):
    point = select_message(view, item)
    key_state = app.user.GetKeyState
    with patch.object(chat_transcript, 'copy_text') as copy, \
         patch.object(app.user, 'GetKeyState', side_effect=lambda key: -32768 if key == 17 else key_state(key)):
        app.user.SendMessageW(view.hwnd, 0x0100, ord('C'), 0)
        copy.assert_called_once_with(app, view.hwnd, item['text'])
    assert app.user.ClientToScreen(view.hwnd, C.byref(point))
    screen_point = (point.x & 0xffff) | ((point.y & 0xffff) << 16)
    with patch.object(chat_transcript, 'copy_text') as copy, \
         patch.object(app.user, 'TrackPopupMenuEx', return_value=1) as open_menu:
        app.user.SendMessageW(view.hwnd, 0x007B, view.hwnd, screen_point)
        open_menu.assert_called_once()
        copy.assert_called_once_with(app, view.hwnd, item['text'])
    assert item['text'].replace('\r\n', '\n') == SNAPSHOT


def verify_scale(pet, dpi):
    with patch.object(app.user, 'GetDpiForWindow', return_value=dpi):
        pet.open_chat()
    chat = pet.chat
    try:
        assert chat.dpi == dpi / 96, (dpi, chat.dpi)
        app.user.ShowWindow(chat.hwnd, 5)
        app.user.SetForegroundWindow(chat.hwnd)
        chat.records.clear()
        chat.history.clear()
        with patch.object(deepseek, 'load_api_key', return_value='ui-test-key'), \
             patch.object(deepseek, 'ask', return_value=SNAPSHOT) as ask:
            chat.set_text('input', QUESTION)
            chat.send()
            deadline = time.monotonic() + 5
            while chat.busy and time.monotonic() < deadline:
                pump(pet)
            assert not chat.busy and ask.call_count == 1
        assert [record[:2] for record in chat.records] == [('user', QUESTION), ('assistant', SNAPSHOT)]
        chat.records.extend(('assistant', text) for text in (TABLE, CODE, MIXED, PLAIN))
        chat.records.extend(('assistant', f'后续第 {index} 条普通回复。' * 5) for index in range(8))
        chat.render_transcript()
        view = chat.transcript
        user, snapshot, table, code, mixed, plain = view.bubbles[:6]
        for item in (user, plain):
            assert item['rich_layout'] is None
            view.scroll_to(item['y'])
            assert item['hwnd'] and item['hwnd'] in view.text_controls
        for item in (snapshot, table, code, mixed):
            assert item['rich_layout'] is not None
            assert_content_box(item)

        formatted = snapshot['rich_layout']
        assert not formatted.formulas
        assert '核心区别：' in text_for(formatted, 'strong')
        code_runs = text_for(formatted, 'code')
        for token in ('bode(G)', 'step(G)', 'margin(G)', 'pole(G)', 'feedback(G,1)', 'B=[8;6;1;5]', 'G=tf(...)'):
            assert token in code_runs, (dpi, token, code_runs)
        visible_text = text_for(formatted)
        assert '**' not in visible_text and '`' not in visible_text and '|' not in visible_text
        assert ('•' in visible_text or '·' in visible_text), visible_text

        grid = table['rich_layout']
        assert grid.boxes, 'Table was not laid out as a grid'
        title = [(x, baseline) for x, baseline, value, _ in grid.text if '题' in value]
        measurements = [(x, baseline) for x, baseline, value, _ in grid.text if '测' in value]
        assert len({baseline for _, baseline in title}) >= 2, 'Long header did not wrap'
        assert len({baseline for _, baseline in measurements}) >= 2, 'Cell contents did not wrap'
        second_column = min(x for x, _ in measurements)
        last_column = min(x for x, _, value, _ in grid.text if '保' in value)
        assert 0 < second_column < last_column
        assert all(second_column <= x < last_column for x, _ in title + measurements)
        assert text_for(grid).count('题') == 16, 'Header contents were lost'
        assert text_for(grid).count('测') == 30, 'Cell contents were lost'

        code_layout = code['rich_layout']
        assert not code_layout.formulas and '```' not in text_for(code_layout)
        assert '$$x^2$$' in text_for(code_layout)
        assert '**这里保留星号**' in text_for(code_layout)
        assert len(mixed['rich_layout'].formulas) == 2
        assert '粗体' in text_for(mixed['rich_layout'], 'strong')
        assert 'tf' in text_for(mixed['rich_layout'], 'code')
        assert SNAPSHOT in chat.text('transcript') and TABLE in chat.text('transcript')
        assert_copy(view, snapshot)

        # Scroll over partial rows, then compare the live paint to a clean redraw.
        offsets = [0, snapshot['y'], snapshot['y'] + snapshot['height'] // 2,
                   table['y'], table['y'] + table['height'] // 2,
                   code['y'], mixed['y'], view.maximum, snapshot['y']]
        for offset in offsets:
            view.scroll_to(offset)
            pump(pet)
            live = capture(view.hwnd)
            assert app.user.RedrawWindow(view.hwnd, None, None, 0x0185)
            pump(pet)
            clean = capture(view.hwnd)
            assert live.tobytes() == clean.tobytes(), (dpi, offset)
            if offset in (snapshot['y'], table['y'], mixed['y']):
                assert len(live.getcolors(live.width * live.height)) > 10
                live.save(OUTPUT / f'markdown-{dpi}-dpi-{offset}.png')
        return {'dpi': dpi, 'scroll_checks': len(offsets), 'table_header_and_cell_wrap': True,
                'formula_and_markdown_mix': True, 'source_copy_verified': True}
    finally:
        chat.close()


def main():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    app.user.SetProcessDPIAware()
    configure_capture()
    errors = []
    old_hook = sys.unraisablehook
    sys.unraisablehook = lambda error: errors.append(repr(error.exc_value))
    pet = app.DesktopPet()
    app.user.ShowWindow(pet.hwnd, 0)
    pet.qa_report = OUTPUT / 'ui-playback.json'
    try:
        with patch.object(deepseek, 'post_chat', side_effect=AssertionError('QA must stay offline')) as network:
            scales = [verify_scale(pet, dpi) for dpi in (96, 144)]
            network.assert_not_called()
        assert not errors, errors
        report = {'scales': scales, 'network_calls': 0, 'native_callback_errors': errors}
        (OUTPUT / 'ui-validation.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
        print(json.dumps(report, indent=2))
    finally:
        if pet.chat:
            pet.chat.close()
        app.user.DestroyWindow(pet.hwnd)
        sys.unraisablehook = old_hook


if __name__ == '__main__':
    main()
