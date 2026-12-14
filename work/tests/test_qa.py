"""Offline regressions for the packaged playback verification interface."""

import unittest
from pathlib import Path
from unittest.mock import Mock, call

from citlali_pet.qa import PlaybackQA


class PlaybackQATests(unittest.TestCase):
    def test_regular_launch_does_not_enable_automation(self):
        qa = PlaybackQA(['--chat'])
        self.assertFalse(qa.enabled)
        self.assertFalse(qa.finished(10_000))

    def test_command_line_and_reports(self):
        for action in ('drag', 'walk', 'stomp', 'reading', 'drinking', 'standing'):
            with self.subTest(action=action):
                qa = PlaybackQA(
                    [
                        '--qa-seconds',
                        '10',
                        '--qa-passive',
                        '--qa-scale',
                        '1.3',
                        '--qa-assets',
                        'example',
                        f'--qa-{action}',
                    ]
                )
                self.assertTrue(qa.enabled and qa.passive)
                self.assertEqual(qa.scale, 1.3)
                self.assertEqual(qa.assets, Path('example'))
                self.assertEqual(qa.report_path.name, f'{action}-playback-qa.json')
                self.assertFalse(qa.finished(9.99))
                self.assertTrue(qa.finished(10))

    def test_return_to_standing_is_queued_once_and_only_after_action_starts(self):
        for name in ('drinking', 'reading'):
            qa = PlaybackQA(['--qa-seconds', '20', f'--qa-{name}'])
            pet = Mock(started=80.0, current='standing')
            qa.advance(pet, 80.2)
            pet.switch.assert_not_called()
            qa.advance(pet, 80.6)
            qa.advance(pet, 81.0)
            pet.switch.assert_called_once_with(name, False)
            pet.current = name
            qa.advance(pet, 81.3)
            qa.advance(pet, 81.6)
            self.assertEqual(
                pet.switch.call_args_list, [call(name, False), call('standing', False)]
            )
