"""Verify drag selection and partial copy in the desktop pet's Win32 chat."""
import ctypes as C
import json
import sys
from unittest.mock import patch

from test_chat_latex_ui import ROOT, app, capture, configure_capture, pump
from citlali_pet.ui import chat_transcript, deepseek


OUTPUT = ROOT / 'work/sources/chat-text-selection-20261210'
REPLY = (
    '开头甲乙 **粗体丙丁** 与 `step(G)` 收尾。  \n'
    '第二行含公式 $x^2$ 和结束。'
)
PLAIN = '普通回复继续使用 Windows 文本选择。'
TABLE = '| 项目 | 方法 | 状态 |\n| --- | --- | --- |\n| 取值 | 原型 | 完成 |'


def coordinates(x, y):
    return (x & 0xffff) | ((y & 0xffff) << 16)


def text_width(view, text, style):
    dc = app.user.GetDC(view.hwnd)
    old_font = app.gdi.SelectObject(dc, view.fonts[style])
    try:
        units = len(text.encode('utf-16-le')) // 2
        size = app.W.SIZE()
        assert app.gdi.GetTextExtentPoint32W(dc, text, units, C.byref(size))
        return size.cx
    finally:
        app.gdi.SelectObject(dc, old_font)
        app.user.ReleaseDC(view.hwnd, dc)


def text_boundary(view, item, needle, position):
    for x, baseline, word, style in item['rich_layout'].text:
        if needle in word:
            prefix = word[:word.index(needle) + position]
            left = x + (text_width(view, prefix, style) if prefix else 0)
            return local_point(view, item, left, baseline - round(5 * view.chat.dpi))
    raise AssertionError(f'Cannot locate visible text {needle!r}')


def local_point(view, item, x, y):
    return (item['x'] + item['px'] + x,
            item['y'] + item['py'] + item['image_space'] - view.offset + y)


def drag(view, start, end):
    app.user.SendMessageW(view.hwnd, 0x0201, 1, coordinates(*start))
    app.user.SendMessageW(view.hwnd, 0x0200, 1, coordinates(*end))
    app.user.SendMessageW(view.hwnd, 0x0202, 0, coordinates(*end))
    assert app.user.GetFocus() == view.hwnd


def copied(view, keypress=True):
    keys = app.user.GetKeyState
    with patch.object(chat_transcript, 'copy_text') as copy, \
         patch.object(app.user, 'GetKeyState', side_effect=lambda key: -32768 if key == 17 else keys(key)):
        if keypress:
            app.user.SendMessageW(view.hwnd, 0x0100, ord('C'), 0)
        else:
            app.user.SendMessageW(view.hwnd, 0x0301, 0, 0)  # WM_COPY
        copy.assert_called_once()
        api, window, text = copy.call_args.args
        assert api is app and window == view.hwnd
        return text.replace('\r\n', '\n')


def verify_selection(pet):
    pet.open_chat()
    chat = pet.chat
    view = chat.transcript
    app.user.ShowWindow(chat.hwnd, 5)
    app.user.SetForegroundWindow(chat.hwnd)
    chat.records = [('assistant', REPLY), ('assistant', PLAIN), ('assistant', TABLE)]
    chat.records.extend(('assistant', f'后续消息 {index}，供测试历史滚动。' * 4)
                        for index in range(10))
    chat.render_transcript()
    mixed, plain, table = view.bubbles[:3]
    view.scroll_to(0)
    pump(pet)
    assert mixed['rich_layout'] and not mixed['hwnd']
    assert plain['rich_layout'] is None and plain['hwnd'] in view.text_controls
    assert REPLY in chat.text('transcript')

    start = text_boundary(view, mixed, '甲乙', 0)
    end = text_boundary(view, mixed, 'step(G)', len('step(G)'))
    expected = '甲乙 粗体丙丁 与 step(G)'
    screen = app.W.POINT(*start)
    assert app.user.ClientToScreen(view.hwnd, C.byref(screen))
    app.signature(app.user, 'WindowFromPoint', app.W.HWND, app.W.POINT)
    assert app.user.WindowFromPoint(screen) == view.hwnd, 'Rich text cannot receive the real mouse hit'

    drag(view, start, end)
    assert copied(view) == expected
    pump(pet)
    selected = capture(view.hwnd)
    box = (start[0], start[1] - 6, end[0], end[1] + 4)
    region = selected.crop(box)
    colours = region.getcolors(region.width * region.height)
    assert any(colour == (189, 220, 255) for _, colour in colours), 'Selection has no visible highlight'
    selected.save(OUTPUT / 'selected-reply.png')
    with patch.object(chat_transcript, 'copy_text') as copy, \
         patch.object(app.user, 'TrackPopupMenuEx', return_value=2) as menu:
        app.user.SendMessageW(view.hwnd, 0x007B, view.hwnd, coordinates(screen.x, screen.y))
        menu.assert_called_once()
        copy.assert_called_once_with(app, view.hwnd, expected)
    drag(view, end, start)
    assert copied(view) == expected

    assert len(mixed['rich_layout'].formulas) == 1
    x, y, formula = mixed['rich_layout'].formulas[0]
    left = local_point(view, mixed, x + 1, y + formula.height // 2)
    right = local_point(view, mixed, x + formula.width - 1, y + formula.height // 2)
    drag(view, left, right)
    assert copied(view, keypress=False) == '$x^2$'

    end = text_boundary(view, mixed, '结束', len('结束'))
    assert end[1] > start[1]
    drag(view, start, end)
    multiline = '甲乙 粗体丙丁 与 step(G) 收尾。\n第二行含公式 $x^2$ 和结束'
    assert copied(view) == multiline
    view.scroll_to(view.maximum)
    assert mixed not in view.visible_bubbles()
    assert copied(view) == multiline
    view.scroll_to(0)
    assert copied(view) == multiline

    view.scroll_to(table['y'] - round(5 * view.chat.dpi))
    table_start = text_boundary(view, table, '取值', 1)
    table_end = text_boundary(view, table, '完成', 2)
    drag(view, table_start, table_end)
    assert copied(view) == '值\t原型\t完成'

    # Check native text selection without invoking the Windows clipboard.
    view.scroll_to(0)
    app.user.SetFocus(plain['hwnd'])
    app.user.SendMessageW(plain['hwnd'], 0x00B1, 0, 4)
    start_index, end_index = app.W.DWORD(), app.W.DWORD()
    app.user.SendMessageW(plain['hwnd'], 0x00B0, C.addressof(start_index), C.addressof(end_index))
    assert (start_index.value, end_index.value) == (0, 4)
    return {'dpi': round(chat.dpi * 96), 'partial_copy': True, 'reverse_drag': True,
            'formula_selection': True, 'multiline_and_scroll': True,
            'selection_highlight': True, 'native_text_selection': True,
            'real_mouse_hit': True, 'context_menu_copy': True, 'table_columns': True}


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
            report = verify_selection(pet)
            network.assert_not_called()
        assert not errors, errors
        report.update(network_calls=0, native_callback_errors=errors)
        (OUTPUT / 'ui-validation.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
        print(json.dumps(report, indent=2))
    finally:
        if pet.chat:
            pet.chat.close()
        app.user.DestroyWindow(pet.hwnd)
        sys.unraisablehook = old_hook


if __name__ == '__main__':
    main()
