"""Install a verified local EXE, retain a backup, and check its visible window."""

import argparse
import ctypes as C
import hashlib
import json
import os
import shutil
import subprocess
import time
from ctypes import wintypes as W
from pathlib import Path

from PyInstaller.archive.readers import CArchiveReader

from checksums import digest

ROOT = Path(__file__).resolve().parent.parent


def install(backup):
    source, target = ROOT / 'work/dist/Citlali.exe', ROOT / 'Citlali.exe'
    expected = digest(source)
    assert expected == digest(ROOT / 'release/Citlali.exe'), 'Release differs from tested EXE'
    archive = CArchiveReader(str(source))
    names = {name.replace('\\', '/'): name for name in archive.toc}
    for name in ('pet-frames.json', 'pet-frames.bin'):
        assert hashlib.sha256(archive.extract(names['assets/' + name])).hexdigest() == digest(
            ROOT / 'work/repaired-assets' / name
        )
    backup.mkdir(parents=True, exist_ok=True)
    for name in ('Citlali.exe', 'pet-settings.json'):
        original, saved = ROOT / name, backup / name
        if original.exists() and not saved.exists():
            shutil.copy2(original, saved)
    subprocess.run([os.sys.executable, str(ROOT / 'work/close_pet.py')], check=True)
    settings = ROOT / 'pet-settings.json'
    legacy = ROOT / 'CitlaliDesktopPet.exe'
    for attempt in range(100):
        try:
            # On the first upgrade wait for the old launcher to release the
            # single-instance mutex and keep its executable in the backup.
            if legacy.is_file():
                legacy.rename(backup / legacy.name)
            shutil.copy2(source, target)
            break
        except PermissionError:
            if attempt == 99:
                raise
            time.sleep(0.1)
    assert digest(target) == expected
    # WM_CLOSE is posted asynchronously. Copying succeeds after the old EXE
    # releases its file, including its final preferences write on shutdown.
    preferences = digest(settings) if settings.exists() else None
    user = C.WinDLL('user32', use_last_error=True)
    kernel = C.WinDLL('kernel32', use_last_error=True)
    callback = C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
    for name, result, args in (
        ('EnumWindows', W.BOOL, (callback, W.LPARAM)),
        ('GetWindowTextW', C.c_int, (W.HWND, W.LPWSTR, C.c_int)),
        ('GetWindowThreadProcessId', W.DWORD, (W.HWND, C.POINTER(W.DWORD))),
        ('GetWindowLongW', W.LONG, (W.HWND, C.c_int)),
        ('IsWindowVisible', W.BOOL, (W.HWND,)),
        (
            'SendMessageTimeoutW',
            C.c_ssize_t,
            (W.HWND, W.UINT, C.c_size_t, C.c_ssize_t, W.UINT, W.UINT, C.POINTER(C.c_size_t)),
        ),
    ):
        function = getattr(user, name)
        function.restype, function.argtypes = result, args
    kernel.OpenProcess.argtypes = [W.DWORD, W.BOOL, W.DWORD]
    kernel.OpenProcess.restype = W.HANDLE
    kernel.QueryFullProcessImageNameW.argtypes = [W.HANDLE, W.DWORD, W.LPWSTR, C.POINTER(W.DWORD)]
    kernel.CloseHandle.argtypes = [W.HANDLE]
    found = []

    @callback
    def inspect(hwnd, _):
        title = C.create_unicode_buffer(128)
        user.GetWindowTextW(hwnd, title, len(title))
        if title.value != 'Citlali Desktop Pet — 茜特菈莉':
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
                and Path(path.value).resolve() == target
            ):
                found.append((hwnd, pid.value))
        finally:
            kernel.CloseHandle(handle)
        return True

    env = os.environ.copy()
    env['TEMP'] = env['TMP'] = r'D:\AI\DeepSeek\tmp'
    subprocess.Popen([str(target)], cwd=ROOT, env=env)
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        found.clear()
        user.EnumWindows(inspect, 0)
        if found and all(user.IsWindowVisible(hwnd) for hwnd, pid in found):
            break
        time.sleep(0.1)
    assert len(found) == 1, 'Installed pet did not create one visible window'
    hwnd, pid = found[0]
    assert user.GetWindowLongW(hwnd, -20) & 0x00080000, 'Window has lost per-pixel transparency'
    response = C.c_size_t()
    assert user.SendMessageTimeoutW(hwnd, 0, 0, 0, 2, 2000, C.byref(response)), (
        'Installed pet is not responsive'
    )
    assert preferences == (digest(settings) if settings.exists() else None), (
        'Preferences changed during installation'
    )
    return {
        'executable_sha256': expected,
        'executable_bytes': target.stat().st_size,
        'release_exe_identical': True,
        'embedded_pack_identical_to_verified_build': True,
        'installed_window': {'pid': pid, 'visible': True, 'layered': True, 'responsive': True},
        'preferences_preserved': True,
    }


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--backup', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    result = install(args.backup.resolve())
    args.output.write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(result, indent=2))
