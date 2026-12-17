"""Verify local reaction cues, refusals and quoted/informational false positives."""

import unittest

from citlali_pet.ui.chat_reactions import ChatReaction, choose_reaction


def choose_expression(question, answer):
    reaction = choose_reaction(question, answer)
    return reaction.expression if reaction else None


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

    def test_short_social_messages(self):
        self.assert_cases(
            'hello', ('你好呀！', '嗨', '你好，今天也一起加油吧！', '你好😉', '你好吗？', 'Hello!')
        )
        self.assert_cases('sleep', ('晚安，明天见。', '晚安呀！'))
        self.assert_cases('wake', ('早安。', 'Good morning'))
        self.assert_cases(
            'wink',
            (
                '谢谢你，辛苦啦！',
                '谢谢啦～',
                '多谢你',
                '谢谢你的耐心',
                '😉',
                'Thank you!',
            ),
        )

    def test_greeting_voice_matches_the_time_mentioned(self):
        for question, key, title in (
            ('茜特菈莉，早安呀', 'wake', '早上好…'),
            ('中午好', 'hello', '中午好…'),
            ('晚上好！', 'hello', '晚上好…'),
            ('Good night', 'sleep', '晚安…'),
            ('谢谢你', 'wink', None),
        ):
            with self.subTest(question=question):
                self.assertEqual(
                    choose_reaction(question, '好呀。'), ChatReaction(key, voice=title)
                )

    def test_reply_mood_is_the_pets_own(self):
        for answer, key in (
            ('我有点困了，先睡一会儿。', 'sleep'),
            ('嗯……我刚睡醒。', 'wake'),
            ('哎呀，我吓了一跳！', 'panic'),
            ('我有点不太相信。', 'suspicious'),
            ('我都想躲起来了。', 'hide'),
            ('我不太开心。', 'annoyed'),
            ('我今天很开心！', 'wink'),
            ('我刚才也没生气。', None),
            ('我开心不起来。', None),
            ('我生气了才怪。', None),
            ('你生气了吧？', None),
            ('「我真的生气了！」', None),
            ('[motion=stomping]', None),
            ('{"motion":"reading"}', None),
        ):
            with self.subTest(answer=answer):
                self.assertEqual(choose_expression('你现在心情怎么样？', answer), key)

    def test_personal_invitations_and_first_person_replies(self):
        for question, answer, action in (
            ('陪我看会儿书吧', '好呀。', 'reading'),
            ('你能陪我一起读书吗？', '嗯！', 'reading'),
            ('茜特菈莉，喝口水吧！', '好。', 'drinking'),
            ('你怎么了？', '哼，我真的生气了！', 'stomping'),
            ('跺跺脚', '哼！', 'stomping'),
            ('你现在在做什么？', '我在看小说。', 'reading'),
            ('陪我聊聊', '我想喝口茶。', 'drinking'),
        ):
            with self.subTest(question=question, answer=answer):
                self.assertEqual(choose_reaction(question, answer).motion, action)

    def test_no_actions_from_refusals_quotes_facts_or_model_directives(self):
        for question, answer in (
            ('喝口水吧', '我不能喝水。'),
            ('陪我读书', '我现在不太方便，没法陪你。'),
            ('不要跺脚', '我真的生气了！'),
            ('别出声，早安', '早安呀。'),
            ('“陪我读书”', '好。'),
            ('`喝口水`', '好。'),
            ('陪我聊聊', '`我想看书`'),
            ('看书有什么好处？', '我在看书。'),
            ('早安，帮我看张图片', '我想喝点水。'),
            ('你生气了吗？', '我没有生气。'),
            ('今天几号？', '我很开心。'),
            ('陪我聊聊', '我渴了。' * 40 + '我在喝水。'),
        ):
            with self.subTest(question=question, answer=answer):
                self.assertIsNone(choose_reaction(question, answer))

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
