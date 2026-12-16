"""Temporarily replace the Windows pointer roles with the pet's native animations."""

import ctypes as C
import logging
import sys
from contextlib import contextmanager
from ctypes import wintypes as W

from ..paths import RESOURCE_DIR
from .win32 import signature, user

CURSOR_IDS = {
    'Normal': 32512,
    'Help': 32651,
    'Working': 32650,
    'Busy': 32514,
    'Precision': 32515,
    'Text': 32513,
    'HandWriting': 32631,
    'Unavailable': 32648,
    'Vertical': 32645,
    'Horizontal': 32644,
    'Diagonal1': 32642,
    'Diagonal2': 32643,
    'Move': 32646,
    'Alternate': 32516,
    'Link': 32649,
    'Pin': 32671,
    'Person': 32672,
}
CURSOR_SIZE = 80
CURSOR_DIR = RESOURCE_DIR / (
    'assets/cursors' if getattr(sys, 'frozen', False) else 'work/repaired-assets/cursors'
)
IMAGE_CURSOR = 2
LR_LOADFROMFILE = 0x10
SPI_SETCURSORS = 0x0057

signature(user, 'SetSystemCursor', W.BOOL, W.HANDLE, W.DWORD)
signature(user, 'DestroyCursor', W.BOOL, W.HANDLE)


def _restore():
    # Reload the user's saved scheme, including any changes made while the pet ran.
    if not user.SystemParametersInfoW(SPI_SETCURSORS, 0, None, 0):
        logging.warning('Could not restore Windows cursors: %s', C.WinError(C.get_last_error()))


@contextmanager
def system_cursors(*, enabled):
    if not enabled:
        yield
        return

    applied = 0
    try:
        try:
            for name, role in CURSOR_IDS.items():
                if not user.LoadCursorW(None, role):
                    continue  # Older Windows versions lack some roles, e.g. Pin and Person.
                path = CURSOR_DIR / f'{name}.ani'
                # Keep the prepared size: LR_DEFAULTSIZE would shrink the
                # whole character and the pointer to about 32 pixels.
                cursor = user.LoadImageW(
                    None, str(path), IMAGE_CURSOR, CURSOR_SIZE, CURSOR_SIZE, LR_LOADFROMFILE
                )
                if not cursor:
                    raise C.WinError(C.get_last_error())
                # SetSystemCursor consumes the private handle on success. Never pass
                # it the shared cursor returned by LoadCursorW.
                if not user.SetSystemCursor(cursor, role):
                    error = C.WinError(C.get_last_error())
                    user.DestroyCursor(cursor)
                    raise error
                applied += 1
            logging.info('Applied %d animated system cursors', applied)
        except OSError as error:
            logging.warning('Could not apply cursor %s: %s', name, error)
            if applied:
                _restore()
                applied = 0
        yield
    finally:
        if applied:
            _restore()
