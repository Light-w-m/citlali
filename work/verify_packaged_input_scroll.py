"""Verify long-draft wheel routing in the actual frozen EXE, without sending."""

import argparse
import ctypes as C
import json
import os
import subprocess
import time
from ctypes import wintypes as W
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
user = C.WinDLL('user32', use_last_error=True)
kernel = C.WinDLL('kernel32', use_last_error=True)
callback = C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
for name, result, args in (
    ('EnumWindows', W.BOOL, (callback, W.LPARAM)),
    ('EnumChildWindows', W.BOOL, (W.HWND, callback, W.LPARAM)),
    ('GetWindowTextW', C.c_int, (W.HWND, W.LPWSTR, C.c_int)),
    ('GetClassNameW', C.c_int, (W.HWND, W.LPWSTR, C.c_int)),
    ('IsWindowVisible', W.BOOL, (W.HWND,)),
    ('GetWindowThreadProcessId', W.DWORD, (W.HWND, C.POINTER(W.DWORD))),
    ('GetDlgItem', W.HWND, (W.HWND, C.c_int)),
    ('GetWindowRect', W.BOOL, (W.HWND, C.POINTER(W.RECT))),
    ('GetWindowLongW', W.LONG, (W.HWND, C.c_int)),
    ('GetWindow', W.HWND, (W.HWND, W.UINT)),
    (
        'SendMessageTimeoutW',
        C.c_ssize_t,
        (W.HWND, W.UINT, C.c_size_t, C.c_ssize_t, W.UINT, W.UINT, C.POINTER(C.c_size_t)),
    ),
    ('PostMessageW', W.BOOL, (W.HWND, W.UINT, C.c_size_t, C.c_ssize_t)),
):
    fn = getattr(user, name)
    fn.restype, fn.argtypes = result, args
kernel.OpenProcess.argtypes = [W.DWORD, W.BOOL, W.DWORD]
kernel.OpenProcess.restype = W.HANDLE
kernel.QueryFullProcessImageNameW.argtypes = [W.HANDLE, W.DWORD, W.LPWSTR, C.POINTER(W.DWORD)]
kernel.CloseHandle.argtypes = [W.HANDLE]


def message(hwnd, kind, wparam=0, lparam=0):
    result = C.c_size_t()
    assert user.SendMessageTimeoutW(hwnd, kind, wparam, lparam, 2, 2000, C.byref(result)), (
        'Frozen chat stopped responding'
    )
    return result.value


def point(hwnd):
    rect = W.RECT()
    assert user.GetWindowRect(hwnd, C.byref(rect))
    return (((rect.left + rect.right) // 2) & 0xFFFF) | (
        (((rect.top + rect.bottom) // 2) & 0xFFFF) << 16
    )


def verify(exe, output, baseline=False):
    found = []

    @callback
    def inspect(hwnd, _):
        title = C.create_unicode_buffer(128)
        user.GetWindowTextW(hwnd, title, len(title))
        if title.value != '茜特菈莉 · 聊天' or not user.IsWindowVisible(hwnd):
            return True
        pid = W.DWORD()
        user.GetWindowThreadProcessId(hwnd, C.byref(pid))
        handle = kernel.OpenProcess(0x1000, False, pid.value)
        if not handle:
            return True
        try:
            path = C.create_unicode_buffer(32768)
            size = W.DWORD(len(path))
            if (
                kernel.QueryFullProcessImageNameW(handle, 0, path, C.byref(size))
                and Path(path.value).resolve() == exe
            ):
                found.append(hwnd)
        finally:
            kernel.CloseHandle(handle)
        return True

    env = os.environ.copy()
    env['TEMP'] = env['TMP'] = r'D:\AI\DeepSeek\tmp'
    process = subprocess.Popen(
        [str(exe), '--qa-seconds', '120', '--qa-standing', '--qa-chat'], cwd=exe.parent, env=env
    )
    parent = None
    try:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            found.clear()
            user.EnumWindows(inspect, 0)
            if found:
                break
            assert process.poll() is None, 'Frozen app exited before opening chat'
            time.sleep(0.05)
        assert len(found) == 1, 'Frozen chat did not open'
        chat = found[0]
        parent = user.GetWindow(chat, 4)
        editor, transcript = user.GetDlgItem(chat, 707), user.GetDlgItem(chat, 708)
        assert editor and transcript
        body = '\r\n'.join(f'{i:03d} 未发送的长草稿，滚动时保留内容。' for i in range(80))
        text = C.create_unicode_buffer(body)
        assert message(editor, 0x000C, 0, C.cast(text, C.c_void_p).value)
        recipients = {
            'input': editor,
            'button': user.GetDlgItem(chat, 701),
            'chat': chat,
            'history': transcript,
        }
        bubbles = []

        @callback
        def find_bubble(hwnd, _):
            kind = C.create_unicode_buffer(32)
            user.GetClassNameW(hwnd, kind, len(kind))
            if kind.value.upper() == 'EDIT' and user.IsWindowVisible(hwnd):
                bubbles.append(hwnd)
            return True

        user.EnumChildWindows(transcript, find_bubble, 0)
        assert bubbles
        recipients['history_bubble'] = bubbles[0]
        position = point(editor)

        def first():
            return message(editor, 0x00CE)

        message(editor, 0x00B1, 15, 35)
        selection = message(editor, 0x00B0)
        samples = []
        for queued in (False, True):
            for name, recipient in recipients.items():
                message(editor, 0x00B6, 0, -10000)
                message(editor, 0x00B6, 0, 40)
                start = first()
                assert start > 10
                before = time.monotonic()
                for delta in (120, -120):
                    if queued:
                        assert user.PostMessageW(
                            recipient, 0x020A, (delta & 0xFFFF) << 16, position
                        )
                        time.sleep(0.06)
                    else:
                        message(recipient, 0x020A, (delta & 0xFFFF) << 16, position)
                    if delta > 0:
                        up = first()
                after = first()
                assert message(editor, 0x00B0) == selection, 'Wheel moved selection'
                samples.append(
                    {
                        'recipient': name,
                        'queued': queued,
                        'before': start,
                        'up': up,
                        'down': after,
                        'roundtrip_ms': round((time.monotonic() - before) * 1000, 3),
                    }
                )
        length = message(editor, 0x000E)
        actual = C.create_unicode_buffer(length + 1)
        message(editor, 0x000D, len(actual), C.cast(actual, C.c_void_p).value)
        assert actual.value == body, 'Frozen draft text changed'
        passed = all(row['up'] < row['before'] and row['down'] == row['before'] for row in samples)
        report = {
            'native_input_lines': message(editor, 0x00BA),
            'draft_chars': len(body),
            'samples': samples,
            'all_recipients_scroll_draft_both_directions': passed,
            'draft_and_selection_preserved': True,
            'api_requests': 0,
            'recorded_baseline': baseline,
        }
        if not baseline:
            assert user.GetWindowLongW(chat, -20) & 0x00000008, 'Chat lost its topmost style'
            assert user.PostMessageW(chat, 0x0006, 0, parent)  # WM_ACTIVATE / WA_INACTIVE
            time.sleep(0.15)
            assert user.IsWindowVisible(chat), 'Losing activation hid the chat'
            message(editor, 0x000D, len(actual), C.cast(actual, C.c_void_p).value)
            assert actual.value == body, 'Losing activation changed the draft'
            assert user.PostMessageW(editor, 0x0100, 27, 0)  # Esc in the input
            deadline = time.monotonic() + 2
            while user.IsWindowVisible(chat) and time.monotonic() < deadline:
                time.sleep(0.05)
            assert not user.IsWindowVisible(chat) and user.IsWindowVisible(parent)
            report.update(floating_chat_survived_deactivation=True, escape_closed_only_chat=True)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
        print(json.dumps(report, indent=2), flush=True)
        if not baseline:
            assert passed, 'Frozen input wheel still stuck; see report'
    finally:
        if parent:
            user.PostMessageW(parent, 0x0010, 0, 0)
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--exe', type=Path, default=ROOT / 'work/dist/CitlaliDesktopPet.exe')
    parser.add_argument(
        '--output', type=Path, default=ROOT / 'work/chat-input-package-validation.json'
    )
    parser.add_argument('--record-baseline', action='store_true')
    args = parser.parse_args()
    verify(args.exe.resolve(), args.output.resolve(), args.record_baseline)
