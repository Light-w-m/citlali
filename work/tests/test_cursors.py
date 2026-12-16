"""Verify cursor ownership and rollback without changing the test desktop."""

import json
import struct
import unittest
from pathlib import Path
from unittest.mock import call, patch

from PIL import Image, ImageDraw

from citlali_pet.ui import cursors

from . import ROOT


class CursorAssetTests(unittest.TestCase):
    def test_manifest_covers_every_role(self):
        path = ROOT / 'assets/cursors/source.json'
        metadata = json.loads(path.read_text(encoding='utf-8'))
        self.assertEqual(set(metadata['files']), {f'{key}.ani' for key in cursors.CURSOR_IDS})
        self.assertEqual(metadata['size'], 256)
        self.assertEqual((metadata['frames'], metadata['duration_ms']), (24, 2000))

    def test_scaled_frame_keeps_soft_edges_and_aligned_hotspot(self):
        from build_cursor_assets import cursor_frame

        image = Image.new('RGBA', (256, 256))
        ImageDraw.Draw(image).ellipse((8, 8, 238, 238), fill='#715394')
        pixels = image.tobytes('raw', 'BGRA', 0, -1)
        header = struct.pack('<IiiHHIIiiII', 40, 256, 512, 1, 32, 0, len(pixels), 0, 0, 0, 0)
        bitmap = header + pixels + bytes(256 * 32)
        directory = struct.pack('<HHH4xHHII', 0, 2, 1, 7, 46, len(bitmap), 22)
        result = cursor_frame(directory + bitmap)
        w, h, x, y, length, offset = struct.unpack_from('<BBxxHHII', result, 6)
        self.assertEqual((w, h, x, y), (80, 80, 2, 14))
        self.assertEqual(length, 40 + h * (w * 4 + 12))
        alpha = result[offset + 43 : offset + 40 + w * h * 4 : 4]
        self.assertEqual((min(alpha), max(alpha)), (0, 255))
        self.assertGreater(sum(0 < a < 255 for a in alpha), w)


class CursorTests(unittest.TestCase):
    def setUp(self):
        replacement = patch.object(cursors, 'user')
        self.user = replacement.start()
        self.addCleanup(replacement.stop)
        guard_start = patch.object(cursors, '_start_guard')
        self.start_guard = guard_start.start()
        self.addCleanup(guard_start.stop)
        self.guard = self.start_guard.return_value
        self.guard.returncode = 0
        self.user.LoadImageW.side_effect = range(100, 117)
        self.user.LoadCursorW.return_value = 1
        self.user.SetSystemCursor.return_value = True

    def test_prepared_size_and_restore_on_error_in_pet(self):
        with self.assertRaisesRegex(RuntimeError, 'playback'):
            with cursors.system_cursors(enabled=True):
                self.user.SystemParametersInfoW.assert_not_called()
                self.assertEqual(len(cursors.CURSOR_IDS), 17)
                self.assertEqual(len(set(cursors.CURSOR_IDS.values())), 17)
                for i, (name, role) in enumerate(cursors.CURSOR_IDS.items()):
                    args = self.user.LoadImageW.call_args_list[i].args
                    self.assertEqual(Path(args[1]).name, f'{name}.ani')
                    self.assertEqual(args[2:], (2, 80, 80, 0x10))
                    self.assertEqual(
                        self.user.SetSystemCursor.call_args_list[i], call(100 + i, role)
                    )
                raise RuntimeError('playback')
        self.user.DestroyCursor.assert_not_called()
        self.user.SystemParametersInfoW.assert_called_once_with(0x57, 0, None, 0)
        self.guard.communicate.assert_called_once_with(b'Q')

    def test_qa_runs_leave_the_real_desktop_alone(self):
        with cursors.system_cursors(enabled=False):
            pass
        self.assertEqual(self.user.mock_calls, [])
        self.start_guard.assert_not_called()

    def test_recovery_unavailable_keeps_windows_pointers_and_runs_pet(self):
        self.start_guard.side_effect = OSError('guard unavailable')
        with self.assertLogs(level='WARNING'), cursors.system_cursors(enabled=True):
            self.start_guard.assert_called_once()
        self.assertEqual(self.user.mock_calls, [])

    def test_guard_retries_failed_restore(self):
        self.user.SystemParametersInfoW.return_value = False
        with self.assertLogs(level='WARNING'), cursors.system_cursors(enabled=True):
            self.guard.communicate.assert_not_called()
        self.guard.communicate.assert_called_once_with(b'')

    def test_missing_theme_does_not_reset_existing_pointers(self):
        self.user.LoadImageW.side_effect = [None]
        with self.assertLogs(level='WARNING'), cursors.system_cursors(enabled=True):
            self.user.SetSystemCursor.assert_not_called()
        self.user.SystemParametersInfoW.assert_not_called()
        self.guard.communicate.assert_called_once_with(b'Q')

    def test_failed_apply_releases_only_unconsumed_handle_and_rolls_back_before_run(self):
        self.user.SetSystemCursor.side_effect = [True, True, False]
        with self.assertLogs(level='WARNING'), cursors.system_cursors(enabled=True):
            self.user.DestroyCursor.assert_called_once_with(102)
            self.user.SystemParametersInfoW.assert_called_once_with(0x57, 0, None, 0)
        self.user.SystemParametersInfoW.assert_called_once()

    def test_absent_pointer_roles_are_skipped(self):
        self.user.LoadCursorW.side_effect = lambda _, role: role not in (32671, 32672)
        with cursors.system_cursors(enabled=True):
            self.assertEqual(self.user.SetSystemCursor.call_count, 15)
            self.user.SystemParametersInfoW.assert_not_called()
        self.user.SystemParametersInfoW.assert_called_once()
