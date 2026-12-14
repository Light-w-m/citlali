"""Keep keyboard navigation, pointer targets and command dispatch in sync."""

import unittest
from unittest.mock import Mock

from citlali_pet.app import DesktopPet
from citlali_pet.ui.menu_view import COMMANDS, HITS, MenuCommand, hit_test


class MenuTests(unittest.TestCase):
    def test_all_commands_have_matching_pointer_and_keyboard_targets(self):
        self.assertEqual(set(COMMANDS), set(MenuCommand))
        self.assertEqual(len(COMMANDS), len(MenuCommand))
        for command in COMMANDS:
            left, top, right, bottom = HITS[command]
            with self.subTest(command=command):
                self.assertEqual(hit_test(left, top), command)
                self.assertEqual(hit_test(right - 1, bottom - 1), command)
                self.assertNotEqual(hit_test(right, bottom - 1), command)
                self.assertNotEqual(hit_test(left, bottom), command)

    def test_submenus_use_their_own_hit_regions(self):
        hits = {123: (2, 4, 12, 20)}
        self.assertEqual(hit_test(5, 10, hits), 123)
        self.assertIsNone(hit_test(15, 35, hits))

    def test_numeric_commands_keep_their_actions_and_sizes(self):
        pet = Mock()
        for command, name in [(11, 'standing'), (12, 'drinking'), (13, 'reading')]:
            DesktopPet.menu_command(pet, command)
            pet.switch.assert_called_once_with(name)
            pet.switch.reset_mock()
        for command, scale in [(31, 0.7), (32, 1.0), (33, 1.3)]:
            DesktopPet.menu_command(pet, command)
            pet.resize.assert_called_once_with(scale)
            pet.resize.reset_mock()
