"""Choose a small chat reaction from local, conservative text rules only."""

import re

# Quoted examples and code describe text; they are not the user's own affection
# or a request to the pet. An unfinished code/quote also consumes its remainder.
_CODE = re.compile(r'(?P<fence>`+|~{3,}).*?(?:(?P=fence)|\Z)', re.S)
_QUOTED = re.compile(
    r'“[^”]*(?:”|$)|‘[^’]*(?:’|$)|「[^」]*(?:」|$)|『[^』]*(?:』|$)'
    r'|"[^"]*(?:"|$)|(?<![a-zA-Z0-9])\'[^\'\n]*(?:\'|$)'
)
_LINK = re.compile(r'!?\[[^\]]*\]\([^)]*\)|https?://\S+', re.I)
_CLAUSES = re.compile(r'[，,。！？!?；;\n]+')
_REFERENCE = re.compile(
    r'为什么|为何|如何|是什么|什么意思|什么含义|怎么(?:说|写)|解释|科普|翻译|英文|英语|日语'
    r'|例句|造句|台词|歌词|这句话|这几个字|关键词|代码|正则|引用|转述'
    r'|别人|有人|他说|她说|文章|故事'
    r'|\b(?:why|explain|translate|meaning|quote|code)\b',
    re.I,
)
_REFUSAL = re.compile(
    r'(?:不|没(?:有)?)(?:太|很|再|想|会|是|够|怎么|那么|这么)?'
    r'(?:喜欢你|爱你|可爱|漂亮|好看|萌|脸红|害羞)'
    r'|(?:不|没(?:有)?)(?:觉得|认为|说|夸).{0,4}(?:可爱|漂亮|好看|喜欢你)'
    r'|(?:不要|不想|不用|不需要|不许|禁止|别(?:再)?|停止).{0,6}'
    r'(?:眨|抱|脸红|害羞|表情|卖萌|调皮)'
    r'|\b(?:not|never)\s+(?:cute|pretty|beautiful)\b'
    r'|\b(?:don[’\']t|do not|never)\s+(?:love|like|hug|wink)\b',
    re.I,
)
_COMPLIMENT = re.compile(
    r'^(?:哇|啊|我(?:觉得|感觉|认为))?\s*(?:你|您|茜特菈莉|茜奶奶)'
    r'(?:(?:真(?:的)?|好|很|太|超(?:级)?|特别|这么|那么|也|非常|又|有点|越来越|今天|还是|怎么|总是)){0,4}'
    r'(?:可爱|漂亮|好看|萌)'
    r'|\byou(?:[’\']re| are)\s+(?:(?:so|really|very)\s+)?(?:cute|pretty|beautiful)\b',
    re.I,
)
_AFFECTION = re.compile(
    r'^(?:我(?:(?:真(?:的)?|好|很|超(?:级)?|特别|也|一直|最|非常)){0,3})?'
    r'(?:喜欢|爱)(?:你|您)(?!的|们|这|那|所)'
    r'|\bi\s+(?:(?:really|so)\s+)?(?:love|like)\s+you\b',
    re.I,
)
_HUG = re.compile(
    r'(?:请(?:你)?|可以|能|想(?:要)?|我想(?:要)?|给(?:我|你)(?:一个)?)?'
    r'(?:抱抱(?:我)?|抱(?:我)?一下)(?:你|嘛|吗|吧|呀|啊|哦|啦|呢|～|~|❤|️|💕|\s)*'
    r'|(?:please\s+)?(?:hug(?: me)?|hugs)(?:\s+please)?',
    re.I,
)
_WINK_REQUEST = re.compile(
    r'(?:请(?:你)?|(?:你|您)?(?:可以|能(?:不能)?)|我想看你|你)?'
    r'(?:给我|向我|对我)?'
    r'眨(?:个|一下|一只)?眼(?:睛)?(?:给我看看|给我看|看看|一下)?'
    r'(?:嘛|吗|吧|呀|啊|哦|啦|呢|～|~|😉|\s)*'
    r'|(?:please\s+)?wink(?:\s+(?:at me|for me))?(?:\s+please)?',
    re.I,
)
_SOCIAL = re.compile(
    r'(?:(?:你好(?:吗|呀|啊|哇)?|嗨(?:呀)?|哈[喽啰]|早(?:上好|安|呀|啊)?|'
    r'晚上好|午安|晚安|下午好|中午好|最近好吗|好久不见|明天见|再见|'
    r'谢谢(?:你|您)?(?:的(?:帮助|陪伴|耐心|回答|鼓励)|帮(?:了)?我(?:很多|大忙)?)?'
    r'(?:啦|呀|啊|哦|呢|哟)?|多谢(?:你|您)?|'
    r'感谢(?:你|您)(?:的(?:帮助|陪伴|耐心|回答|鼓励))?|'
    r'辛苦(?:你)?(?:了|啦)|今天也一起加油吧|😉)'
    r'|(?:hi|hello|hey|good morning|good night|thanks(?: a lot)?|thank you))'
    r'(?:\s*😉)?',
    re.I,
)
_SOCIAL_QUESTION = re.compile(
    r'(?:你(?:今天|现在)?(?:开心吗|心情怎么样|心情好吗|想我了吗|想我吗|会害羞吗)|'
    r'今天(?:过得|感觉)怎么样|陪我(?:聊聊|聊会儿|聊天|说说话))'
    r'(?:呀|啊|呢|吧|～|~|\s)*'
)
_ANSWER_BLUSH = re.compile(
    r'我(?:真的|都有点|有点|都|已经)?(?:脸红|害羞)(?:了|啦|呢|呀)'
    r'|被你(?:这么|这样)?(?:夸|说).{0,8}(?:脸红|害羞)'
)
_ANSWER_WINK = re.compile(r'(?:给你|向你|对你)(?:悄悄)?眨(?:个|一下|了下|一只)?眼')


def _plain_text(value):
    """Remove cited material without joining its surrounding words together."""
    if not isinstance(value, str):
        return ''
    value = _CODE.sub(' ', value)
    value = re.sub(r'^\s*>.*$', ' ', value, flags=re.M)
    value = _LINK.sub(' ', value)
    return _QUOTED.sub(' ', value).strip().casefold()


def _clauses(value):
    return [part.strip(' \t~～…：:') for part in _CLAUSES.split(value) if part.strip(' \t~～…：:')]


def choose_expression(question_text, answer_text):
    """Return ``blush``, ``wink`` or None; never interpret model directives.

    Direct user cues take priority. A refusal suppresses reactions for this
    turn. Reply wording supplements only a small set of personal chat prompts,
    so a factual answer's polite closing cannot trigger a sticker every time.
    """
    question = _plain_text(question_text)
    if not question or _REFUSAL.search(question):
        return None
    clauses = _clauses(question)
    direct = [part for part in clauses if not _REFERENCE.search(part)]
    if any(_WINK_REQUEST.fullmatch(part) for part in direct):
        return 'wink'
    if any(
        _COMPLIMENT.search(part) or _AFFECTION.search(part) or _HUG.fullmatch(part)
        for part in direct
    ):
        return 'blush'
    if clauses and all(_SOCIAL.fullmatch(part) for part in clauses):
        return 'wink'
    if not _SOCIAL_QUESTION.fullmatch(question.rstrip('。！？!?')):
        return None
    answer = _plain_text(answer_text)
    if len(answer) > 120 or _REFUSAL.search(answer) or _REFERENCE.search(answer):
        return None
    if _ANSWER_BLUSH.search(answer):
        return 'blush'
    if _ANSWER_WINK.search(answer):
        return 'wink'
    return None
