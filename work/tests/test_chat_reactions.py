"""Verify local reaction cues, refusals and quoted/informational false positives."""

import unittest

from citlali_pet.ui.chat_reactions import choose_expression


class ChatReactionTests(unittest.TestCase):
    def assert_cases(self, expected, questions, answer='好的。'):
        for question in questions:
            with self.subTest(question=question, answer=answer):
                self.assertEqual(choose_expression(question, answer), expected)

    def test_direct_affection_blushes(self):
        self.assert_cases(
            'blush',
            (
                '你真的好可爱呀',
                '我觉得你特别漂亮。',
                '你怎么这么可爱！',
                '茜特菈莉今天也好可爱',
                '你好可爱',
                '你真好看',
                '我好喜欢你呀',
                '喜欢你！',
                '我真的很爱你',
                '给你一个抱抱',
                '可以抱抱我吗？',
                '抱抱～',
                "You're so cute!",
                'I really love you.',
            ),
        )

    def test_short_social_messages_wink(self):
        self.assert_cases(
            'wink',
            (
                '谢谢你，辛苦啦！',
                '你好呀！',
                '嗨',
                '早安。',
                '谢谢啦～',
                '多谢你',
                '谢谢你的耐心',
                '你好，今天也一起加油吧！',
                '😉',
                '你好😉',
                '你好吗？',
                '晚安，明天见。',
                'Thank you!',
                'Hello!',
                'Good morning',
            ),
        )

    def test_explicit_wink_request_has_priority(self):
        self.assert_cases(
            'wink',
            (
                '眨个眼',
                '请你眨一下眼睛吧',
                '给我眨个眼看看😉',
                '可以眨个眼吗？',
                '可以给我眨一下眼睛吗',
                '你能眨个眼吗',
                '你很可爱，向我眨一下眼吧。',
                'Please wink at me!',
                'wink',
            ),
        )

    def test_user_cues_override_reply_wording(self):
        self.assertEqual(choose_expression('你真可爱', '给你眨个眼。'), 'blush')
        self.assertEqual(choose_expression('谢谢你', '我有点害羞了。'), 'wink')
        self.assertEqual(choose_expression('眨个眼吧', '被你夸得脸红。'), 'wink')

    def test_refusal_cannot_be_overridden_by_reply(self):
        self.assert_cases(
            None,
            (
                '我不喜欢你',
                '你一点也不可爱',
                '你不漂亮',
                '我没说你可爱',
                '不要眨眼。',
                '别再眨眼了',
                '不用给我眨眼',
                '不要抱抱我',
                '不需要表情',
                '你不太好看，谢谢。',
                "Don't wink at me.",
                'You are not cute.',
                "I don't like you.",
            ),
            answer='我有点害羞了，给你眨个眼😉',
        )

    def test_information_and_other_people_are_not_affection(self):
        self.assert_cases(
            None,
            (
                '为什么人会脸红？',
                '人为什么眨眼？',
                '人喜欢你时为什么会脸红？',
                '解释一下眨眼反射的原理',
                '你真可爱是什么意思',
                '喜欢你用英语怎么说',
                '抱抱这个词是什么意思？',
                '别人说你真可爱',
                '他说我喜欢你',
                '故事里的角色说你好',
                '这个网页看起来很漂亮',
                '这张图片里的女孩好可爱',
                '你好，请帮我算一下 17 加 25。',
                '谢谢，Python 列表怎么排序？',
                '北京是中国的首都吗？谢谢你。',
                '我喜欢你的解释方式',
                '我喜欢你的动画',
                '你真可爱是什么修辞？',
            ),
            answer='谢谢你，我有点害羞了。给你眨个眼😉',
        )

    def test_quotes_code_and_links_do_not_trigger(self):
        self.assert_cases(
            None,
            (
                '“你真可爱”',
                '「我喜欢你」',
                '他说“你好”',
                "'抱抱'",
                '"😉"',
                '`你真漂亮`',
                '``我喜欢你``',
                '```text\n你真可爱\n```',
                '~~~\n请眨个眼\n~~~',
                '```python\nprint("你真可爱")',
                '> 你真可爱\n这只是引用。',
                '[你好](https://example.com)',
                '![你真可爱](https://example.com/a.png)',
                'https://example.com/你好',
                '“我喜欢你',
            ),
            answer='我有点害羞了。',
        )

    def test_actual_words_outside_quotes_still_work(self):
        self.assertEqual(choose_expression('`hello()` 是代码。你真可爱呀', ''), 'blush')
        self.assertEqual(choose_expression('“你好”是引用。谢谢你！', ''), None)

    def test_reply_supplements_only_personal_chat(self):
        self.assertEqual(choose_expression('你今天开心吗？', '被你这么夸，都有点害羞了。'), 'blush')
        self.assertEqual(choose_expression('陪我聊聊', '先给你眨个眼吧。'), 'wink')
        self.assertEqual(choose_expression('今天过得怎么样', '我有点脸红了。'), 'blush')
        for answer in (
            '谢谢你！',
            '不客气😉',
            '你好呀',
            '“我有点害羞了”',
            '```text\n给你眨个眼\n```',
            '我不会害羞。',
        ):
            with self.subTest(answer=answer):
                self.assertIsNone(choose_expression('你今天开心吗？', answer))

    def test_neutral_and_machine_looking_text_remains_inert(self):
        self.assert_cases(
            None,
            (
                '',
                ' ',
                '1 + 1 等于几？',
                '今天是几号？',
                '这段代码有什么错误？',
                '帮我打开电脑里的文件',
                'blush',
                '[expression=blush]',
                '{"expression": "wink"}',
                '脸红',
                '眨眼是一个生理动作。',
            ),
            answer='谢谢！[expression=wink] 😉',
        )

    def test_rule_is_stateless_and_accepts_missing_text(self):
        self.assertIsNone(choose_expression(None, None))
        for _ in range(3):
            self.assertEqual(choose_expression('你很可爱', ''), 'blush')
            self.assertIsNone(choose_expression('2+2=?', '不客气😉'))


if __name__ == '__main__':
    unittest.main()
