"""小精灵的日记与每周来信。

纯本地模板生成，不联网、不调用模型；同样的日期与写作数据总会得到同样的文字，
方便快照、导出明信片与测试。

文案是“事件驱动”的：先看今天发生了什么（目标、专注、连续写作、成就、互动、
深夜/清晨、周末/月初月末……），再按「标题池 + 开头 + 事实句 + 小事件 + 阶段口吻」
组合成一篇小记。每个阶段用词不同，同一只小精灵会随着成长越来越像一个老朋友。
"""

from __future__ import annotations

import hashlib
from datetime import date, datetime, timedelta
from typing import Any, Dict, Iterable, List, Mapping


_WEEKDAYS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")

_STAGE_ORDER = ("数码蛋", "幼年期", "成长期", "成熟期", "完全体", "究极体")

_STAGE_CLOSINGS: Dict[str, tuple[str, ...]] = {
    "数码蛋": (
        "{name}把今天的小发现藏进蛋壳里，慢慢孵着。",
        "{name}还软乎乎的，却已经把这一天记住了。",
        "{name}在蛋壳里翻了个身，悄悄对你说晚安。",
    ),
    "幼年期": (
        "{name}把叶子贴在窗边，认真记住了今天。",
        "{name}晃了晃刚长出来的小叶子，把这一天收好了。",
        "{name}歪着脑袋听完今天的故事，眯起眼睛笑了。",
    ),
    "成长期": (
        "{name}背着小背包，把今天的发现装进了最里面一格。",
        "{name}把新长出的叶子理了理，觉得今天又懂了一点世界。",
        "{name}好奇地探了探头，把这份小记折好夹进了书里。",
    ),
    "成熟期": (
        "{name}推了推圆框眼镜，把这一页仔细读了一遍。",
        "{name}合上手里的书，觉得今天很值得留下来。",
        "{name}在书页边画了个小小的记号，把今天放进了记忆架。",
    ),
    "完全体": (
        "{name}披好小披风，把今天稳稳当当地记在了心里。",
        "{name}点了点胸前的金扣子，觉得今天没有白过。",
        "{name}站得笔直，把这份回忆收进了披风的内袋。",
    ),
    "究极体": (
        "{name}把光晕调暗了一点，陪你安静地看着这一页。",
        "{name}温和地笑了笑，把今天轻轻放进了记忆最深处。",
        "{name}把书签夹好，柔声说：今天这样就很好。",
    ),
}

_WEEK_GREETINGS: Dict[str, tuple[str, ...]] = {
    "数码蛋": ("你好呀，我是{name}。", "嗨，{name}给你写信啦。", "{name}从蛋壳里探出头来，想跟你说说话。"),
    "幼年期": ("你好呀，我是{name}。", "这一周过完啦，{name}有好多话想告诉你。", "{name}抱着小叶子，来给你送信啦。"),
    "成长期": ("嗨，我是{name}。", "一周的小冒险结束啦，{name}来跟你对一对发现。", "书页又翻过一周，{name}想把收集到的故事讲给你听。"),
    "成熟期": ("你好，我是{name}。", "这一周的书页翻完了，{name}想和你坐下来聊聊。", "{name}合上手里的书，给你写下了这封周信。"),
    "完全体": ("你好呀，我是{name}。", "这一周结束了，{name}披着披风来给你做个小结。", "{name}站在书桌边，把这一周的故事念给你听。"),
    "究极体": ("见字如面，我是{name}。", "又一周过去了，{name}把这段时光慢慢讲给你听。", "{name}把光晕调得柔和，写下这封来自书桌的信。"),
}

_WEEK_PROMISES: Dict[str, tuple[str, ...]] = {
    "数码蛋": (
        "下周也慢慢来，写一点就算一点。",
        "下周{name}还会在蛋壳里等你，写下一个字也很好。",
    ),
    "幼年期": (
        "下周也一起写一点点吧，{name}会记得给你留一盏小灯。",
        "不用急，下周我们一个字一个字地往前走。",
    ),
    "成长期": (
        "下周{name}还想背着小背包，继续陪你去看新的句子。",
        "下周也请继续写下去吧，{name}会一直在旁边看着。",
    ),
    "成熟期": (
        "下周也慢慢写，{name}会陪你翻到下一页。",
        "愿下周的书页里，依然有让你愿意停下来的句子。",
    ),
    "完全体": (
        "下周{name}也会站在这里，陪你把故事写得更稳。",
        "不必追求完美，下周能坐下来写几行，就已经很好。",
    ),
    "究极体": (
        "下周也按自己的节奏来，{name}会把灯一直留着。",
        "愿下周的你，写得更从容，也过得更松快。",
    ),
}

_ZERO_TITLES = (
    "安静的书桌日",
    "今天在等一页新字",
    "书页歇了一天",
    "小叶子晒太阳的日子",
    "台灯没有打开的一天",
    "把空白也收好的日子",
)
_ZERO_BODIES = (
    "今天没有新字，书桌安安静静的。{name}把叶子晒暖了，等你下次打开文档。",
    "{name}把书签夹好，安静地守了一天。没动笔也没关系，明天再写一个字也很好。",
    "今天的墨水瓶没有打开，{name}打了个小小的哈欠，把台灯留着。",
    "今天没有新字。{name}在书桌边发了会儿呆，把想说的话都收进了嫩芽里。",
    "这一页空着，{name}却把椅子擦得干干净净，等你哪天再坐回来。",
    "今天没有动笔，{name}把窗边的光收了一点，留给你明天用。",
)

_FOCUS_ONLY_TITLES = (
    "没有写字，也认真陪了你一会儿",
    "一段安静的专注时光",
    "台灯下的二十五分钟",
    "先专注，再慢慢写",
    "今天用专注和你待了一阵",
)
_FOCUS_ONLY_OPENINGS = (
    "今天没有写新字，但{name}陪你安静地专注了 {focus_minutes} 分钟。",
    "今天书页空着，注意力却被好好收在了台灯下。{name}陪你完成了 {focus_minutes} 分钟的专注。",
    "没有新增的字句，不过{name}陪你坐了下来，专注了 {focus_minutes} 分钟。",
    "今天没来得及写字，可你认真专注了 {focus_minutes} 分钟，{name}把这份安静也记下了。",
)

_LIGHT_TITLES = (
    "字句慢慢长出了叶子",
    "台灯下的一小段",
    "轻轻的几行字",
    "书页翻过了新的一页",
    "今天落下了一小片字句",
    "写了一点，也很好",
)
_MID_TITLES = (
    "今天写得很顺",
    "书页沙沙地响了一下午",
    "字句排着队往前走",
    "墨水在纸上跑得很欢",
    "一页一页把想法安顿好",
    "今天的思路找到了座位",
)
_HEAVY_TITLES = (
    "一整天都在和文字打交道",
    "书桌今天特别热闹",
    "写了一座小小的文字山",
    "墨水瓶都露出底了",
    "把一整天的念头都写下来了",
    "今天的故事很长",
)

_GOAL_TITLES = ("今天的目标，稳稳达成了", "小目标也被好好接住了", "达标的书桌亮了一盏灯")
_FOCUS_TITLES = ("写着写着，还专注了一会儿", "台灯下的一段专注", "把注意力收进来的一天")
_STREAK_TITLES = ("连续写作，书页连成了线", "今天也没有断笔", "一盏灯，一天一天亮着")
_ACHIEVE_TITLES = ("今天多了一枚成长印记", "解锁了一个新的小成就", "书页里夹进了一枚新书签")
_RETURN_TITLES = ("重新坐回书桌前的一天", "回来啦，第一行字在等你", "书桌又亮起来了")

_WRITING_OPENINGS: Dict[str, tuple[str, ...]] = {
    "light": (
        "今天慢慢写下了 {words} 个字，像在书页边种下几粒小种子。",
        "今天写了 {words} 个字，不多，却让桌面重新有了温度。",
        "今天落在纸上的字不多，{words} 个，{name}却把它们一个个都收好了。",
        "写下 {words} 个字，像是给今天留了一个小小的记号。",
        "今天有 {words} 个字出生了，字句还带着刚长出来的软乎乎的劲儿。",
    ),
    "mid": (
        "今天写下了 {words} 个字，字句排着队，一步一步往前走。",
        "今天落在纸上的字有 {words} 个，书页沙沙地响了好一阵。",
        "今天的思路找到了座位，{words} 个字安安稳稳地坐了下来。",
        "写下了 {words} 个字，墨水在纸上跑得很欢。",
        "今天有 {words} 个字长成了句子，{name}在旁边看得眼睛发亮。",
    ),
    "heavy": (
        "今天写下了 {words} 个字，书桌都被文字铺满了。",
        "今天写了 {words} 个字，墨水瓶都跟着见底了一点。",
        "一整天的念头慢慢落下来，变成了 {words} 个安安稳稳的字。",
        "今天有 {words} 个字落了地，像是写下了一座小小的文字山。",
        "今天写了 {words} 个字，书页一页接一页，热闹得像一场小雨。",
    ),
}

_GOAL_LINES = (
    "今天的目标达成了，嫩芽也悄悄长高了一点。",
    "小目标被你稳稳接住了，{name}在心里悄悄鼓了掌。",
    "目标达成！{name}把这一句写进了今天最亮的那一格。",
)
_RISE_LINES = (
    "比昨天多写了 {delta} 个字，字句正在往上长。",
    "和昨天相比，今天多往前走了 {delta} 个字。",
    "今天的字比昨天多了 {delta} 个，{name}觉得这条小路越来越宽了。",
)
_RETURN_LINES = (
    "昨天书桌空着，今天你又回来了，{name}很高兴。",
    "隔了一天重新坐下，第一行字往往需要一点勇气，你做到了。",
    "书桌重新亮起来的时候，{name}悄悄把椅子往前推了推。",
)
_STREAK_LINES = (
    "已经连续 {streak} 天写作啦，{name}每天都记得给你留一盏灯。",
    "连续 {streak} 天没有断笔，书页正在慢慢连成一条路。",
    "这是连续写作的第 {streak} 天，习惯已经悄悄长出根了。",
)
_STREAK_BIG_LINES = (
    "连续 {streak} 天写作，书页都快连成一本书了。",
    "{streak} 天没有断笔，这已经不只是坚持，而是长在生活里的一部分了。",
)
_ACHIEVEMENT_LINES = (
    "今天还解锁了「{title}」，那是一枚新的成长印记。",
    "书页里多了一枚「{title}」的书签，{name}把它擦了又擦。",
    "新的成就「{title}」亮起来了，它会被收进小精灵的纪念册里。",
)
_INTERACTION_LINES = (
    "我们今天还互动了 {count} 次，默契 +{bond}，{name}偷偷记了很久。",
    "一起玩闹了 {count} 次，默契又多了 {bond} 分，书桌边热闹了不少。",
    "今天有 {count} 次小小的互动，{name}每一下都认真回应了。",
)
_NIGHT_LINES = (
    "夜里的字句格外安静，台灯的光落在这一页上，像一个小小的岛。",
    "今天动笔的时候夜色已经深了，{name}把炉火调小，安静地陪在旁边。",
    "深夜的书桌只剩下你和{name}，字句在灯下慢慢亮着。",
)
_EARLY_LINES = (
    "清晨的第一笔总是很轻，像是把一天的窗户先推开了一条缝。",
    "今天的字是在清晨落下的，{name}也跟着醒得很早，把叶子上的露水抖了抖。",
    "早起写下的句子格外清楚，{name}把第一缕光也收进了书页里。",
)
_CALENDAR_LINES = (
    "周末的书桌可以慢一点，{name}也跟着把步子放轻了。",
    "新的一月开始啦，{name}把第一页留给了新的故事。",
    "月末了，{name}把这一页仔仔细细夹进了书架的最里面。",
    "今天是一周的尾巴，{name}把散落的字句都归拢好了。",
)
_FOCUS_LINES = (
    "今天还陪着你专注了 {minutes} 分钟，注意力被好好收在了台灯下。",
    "完成了 {minutes} 分钟的专注写作，{name}在旁边安安静静地没打扰你。",
    "专注了 {minutes} 分钟，{name}把这段时间也夹进了今天的书页里。",
)
_MEMORY_LINE = "还记得今天的一件小事：{title}。"

# —— 每日小事件 / 每日小任务 / 用户留言与回信 ——
# 小事件是“它自己找乐子”，语气很轻，不做强提醒；台词短，便于在小屏幕气泡里显示。
_DAILY_EVENT_POOL = (
    {
        "key": "bookmark",
        "title": "找到一枚旧书签",
        "line": "从书页缝里翻出一枚旧书签，叼在嘴里晃了晃。",
        "diary": "它在书页缝里找到一枚旧书签，叼在嘴里开心地晃了晃，像捡到了一个小秘密。",
    },
    {
        "key": "inkbottle",
        "title": "偷闻墨水瓶",
        "line": "趴在墨水瓶边嗅了嗅，鼻尖沾了一点墨香。",
        "diary": "它偷偷凑近墨水瓶闻了闻，鼻尖沾上一点墨香，打了个小喷嚏。",
    },
    {
        "key": "keyboard",
        "title": "趴在键盘边",
        "line": "趴在键盘边上，听你敲字的声音。",
        "diary": "它趴在键盘边上，听你敲字，尾巴跟着节奏一下一下地晃。",
    },
    {
        "key": "cursor",
        "title": "追着光标看",
        "line": "眼睛跟着屏幕上的光标，一眨一眨地追。",
        "diary": "它追着屏幕上的光标看了一小会儿，眼睛里像落了星星。",
    },
    {
        "key": "inkberry",
        "title": "发现一颗旧墨果",
        "line": "在桌角发现一颗旧墨果，舍不得吃，先收了起来。",
        "diary": "它在桌角发现一颗旧墨果，舍不得吃，悄悄收进了口袋里。",
    },
)

_DAILY_TASK_POOL = (
    {
        "key": "words_200",
        "title": "写满 200 字",
        "desc": "今天新增 200 字",
        "line": "它安静地守着文档，等你写下今天的两百字。",
        "done_line": "它在小本子上画了一颗小星星，庆祝你写满了 200 字。",
    },
    {
        "key": "focus_25",
        "title": "专注 25 分钟",
        "desc": "完成一段 25 分钟的专注写作",
        "line": "书页摊开，它陪你安静地读完这一小段。",
        "done_line": "它轻轻拍了拍手，为这 25 分钟的专注庆祝。",
    },
    {
        "key": "open_yesterday",
        "title": "打开昨天的文档",
        "desc": "打开一份昨天写过的 Word 文档",
        "line": "它翻着昨天留下的书页，等你打开那份文档。",
        "done_line": "它找到了昨天的那一页，开心地晃了晃叶子。",
    },
)

_NOTE_REACTIONS: Dict[str, tuple[str, ...]] = {
    "happy": (
        "听完眼睛弯成了两道小月牙，尾巴轻轻晃了晃。",
        "开心地把这句话念了一遍，嫩芽都跟着抖了抖。",
        "笑得滚到了书桌上，又很快爬起来坐好。",
    ),
    "shy": (
        "耳朵红了红，把小脸埋进肚皮里，又忍不住探出来看你。",
        "害羞地用爪子蹭了蹭脸，小声说会把这句话藏好。",
        "把脸躲到叶子后面，只露出两只亮晶晶的眼睛。",
    ),
    "serious": (
        "认真地把这句话记在了小本子上，还点了点头。",
        "坐直了身子，一字一句把这句话收进了记忆里。",
        "拿出小铅笔，把这句话轻轻抄在了书页边上。",
    ),
}
_NOTE_REACTION_LABELS = {"happy": "开心", "shy": "害羞", "serious": "认真记下"}

_INTERACTION_LINES: Dict[str, tuple[str, ...]] = {
    "pet": (
        "蹭了蹭你的手心，眼睛弯成了小月牙。",
        "被摸得眯起了眼，头顶的嫩芽轻轻晃了晃。",
        "把脑袋往你手心里拱了拱，咕噜了一声。",
    ),
    "play": (
        "抱着你的手指转了个圈，笑得很开心。",
        "追着你的指尖蹦了两下，尾巴一甩一甩。",
        "把小书包里的宝贝都翻出来给你看。",
    ),
    "feed": (
        "小口小口啃着墨果，脸颊鼓成了一小团。",
        "接过墨果，认真地闻了闻，然后开心地咬了一口。",
        "吃完墨果舔了舔嘴角，眼睛都亮了。",
    ),
    "nap": (
        "打了个小哈欠，把脑袋枕在你的手边睡着了。",
        "缩成一团，把嫩芽收进怀里，呼吸慢慢变轻。",
        "拉过一页纸当小被子，乖乖闭上了眼。",
    ),
    "wake": (
        "迷迷糊糊睁开眼，看见是你，立刻笑了一下。",
        "揉了揉眼睛，伸了个小懒腰，又精神起来。",
        "从纸页堆里探出头，软软地叫了你一声。",
    ),
    "pose": (
        "站得笔直，把手背在身后，摆了一个认真的姿势。",
        "歪了歪脑袋，像在拍一张小小的证件照。",
        "晃了晃披风，学着大人物的样子挺起了胸。",
    ),
    "highfive": (
        "踮起脚，用软乎乎的小爪子和你击了个掌。",
        "高高举起手，啪地一声，笑得眼睛都没了。",
        "跳起来击掌，落地时还晃了一下，自己也笑了。",
    ),
    "eraser": (
        "接过橡皮，认认真真擦掉一小块写歪的字。",
        "抱着橡皮点点头，像在说“这里交给我”。",
        "用橡皮的一角碰了碰你的手指，轻轻笑了一声。",
    ),
    "read": (
        "捧起书，安安静静地陪你读了一会儿。",
        "把书翻到同一页，和你肩并肩坐着。",
        "小声念着书上的句子，读着读着就弯起了眼睛。",
    ),
}


def _daily_event(day: str) -> Dict[str, Any]:
    seed = _seed(f"{day}|daily-event")
    item = dict(_DAILY_EVENT_POOL[seed % len(_DAILY_EVENT_POOL)])
    return item


def daily_event_for_day(day: str, stage_name: str = "") -> Dict[str, Any]:
    """按日期确定地挑一件每日小事件；同一天、同一阶段总是一样的。"""
    item = _daily_event(str(day or ""))
    # 阶段只影响极少数细节，让它长大后讲同一件事的语气略微不同；当前保持内容稳定。
    if stage_name:
        item["stage_name"] = str(stage_name)
    return item


def daily_task_for_day(day: str, stage_name: str = "") -> Dict[str, Any]:
    """按日期确定地挑一个每日小任务（写 200 字 / 专注 25 分钟 / 打开昨天文档）。"""
    seed = _seed(f"{day}|daily-task")
    item = dict(_DAILY_TASK_POOL[seed % len(_DAILY_TASK_POOL)])
    if stage_name:
        item["stage_name"] = str(stage_name)
    return item


def interaction_line(action: str, seed_text: str = "") -> str:
    """从动作台词池里按种子挑一句短台词；动作未知时返回空串。"""
    options = _INTERACTION_LINES.get(str(action or ""))
    if not options:
        return ""
    return _pick(options, _seed(f"{action}|{seed_text}"))


def note_reaction_for(day: str, note: str) -> tuple[str, str]:
    """返回用户留言的反应键与反应台词（开心/害羞/认真记下）。"""
    seed = _seed(f"{day}|note|{note}")
    key = ("happy", "shy", "serious")[seed % 3]
    return key, _pick(_NOTE_REACTIONS[key], seed, 1)


def note_reaction_label(key: str) -> str:
    return _NOTE_REACTION_LABELS.get(str(key or ""), "")

_EVENT_KEYWORDS = {
    "quiet": "安静书桌",
    "light": "轻写一笔",
    "mid": "顺畅成章",
    "heavy": "文字丰收",
    "focus": "专注陪伴",
    "goal": "目标达成",
    "streak": "连续笔耕",
    "return": "重新起笔",
    "rise": "字句向上",
    "achievement": "成长印记",
    "interaction": "亲密互动",
    "weekend": "周末慢写",
    "month_start": "月初开篇",
    "month_end": "月末收束",
    "night": "夜灯下",
    "early": "清晨落笔",
}

_WEEK_TITLES = (
    "{start} 到 {end} 的一封来信",
    "{start} 到 {end} 的小结",
    "这一周，{name}想对你说",
    "把这一周折成一封短信",
    "{name}的本周书页",
)
_WEEK_KEYWORDS = {
    "daily": ("日日笔耕", "每天都写了一点"),
    "focus": ("专注小火苗", "把注意力收进来的一周"),
    "goal": ("目标稳稳的", "小目标一个接一个"),
    "heavy": ("文字丰收", "长长的一周"),
    "night": ("夜灯光下", "夜里也在写的人"),
    "early": ("清晨落笔", "从早晨开始的一周"),
    "interaction": ("黏人陪伴", "被好好回应的一周"),
    "quiet": ("安静蓄力", "把下一次出发先攒好"),
    "steady": ("慢慢生长", "按自己的节奏走"),
}


def _seed(text: str) -> int:
    return int(hashlib.sha256(text.encode("utf-8")).hexdigest()[:8], 16)


def _pick(options: Iterable[str], seed: int, offset: int = 0) -> str:
    items = tuple(options)
    return items[(seed + offset) % len(items)]


def _human_date(value: str) -> str:
    try:
        parsed = datetime.strptime(value, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return str(value or "")
    return f"{parsed.month}月{parsed.day}日"


def _stage_key(stage_name: str) -> str:
    name = str(stage_name or "")
    return name if name in _STAGE_ORDER else "幼年期"


def _stage_closing(stage_name: str, seed: int, offset: int) -> str:
    return _pick(_STAGE_CLOSINGS.get(_stage_key(stage_name), _STAGE_CLOSINGS["幼年期"]), seed, offset)


def _weekday(day: str) -> tuple[bool, bool, bool, str]:
    try:
        parsed = datetime.strptime(day, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return False, False, False, ""
    weekday = _WEEKDAYS[parsed.weekday()]
    weekend = parsed.weekday() >= 5
    month_start = parsed.day == 1
    month_end = (parsed + timedelta(days=1)).day == 1
    return weekend, month_start, month_end, weekday


def _hour_of(value: str) -> int | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text).hour
    except (TypeError, ValueError):
        return None


def _achievement_titles(values: Iterable[Any] | None) -> List[str]:
    titles: List[str] = []
    for item in values or ():
        if isinstance(item, Mapping):
            title = str(item.get("title") or "")
        else:
            title = str(item or "")
        if title and title not in titles:
            titles.append(title)
    return titles


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return default


def _summarize_days(days: Iterable[Mapping[str, Any]]) -> Dict[str, Any]:
    total_words = 0
    total_minutes = 0
    total_focus = 0
    total_interactions = 0
    total_bond = 0
    active_days = 0
    goal_days = 0
    focus_days = 0
    night_days = 0
    early_days = 0
    best_day = ""
    best_words = 0
    best_streak = 0
    for item in days:
        if not isinstance(item, Mapping):
            continue
        words = max(0, _safe_int(item.get("words")))
        minutes = max(0, _safe_int(item.get("minutes")))
        focus = max(0, _safe_int(item.get("focus_minutes")))
        interactions = max(0, _safe_int(item.get("interactions")))
        bond = max(0, _safe_int(item.get("bond_gain")))
        events = {str(value) for value in (item.get("events") or ())}
        total_words += words
        total_minutes += minutes
        total_focus += focus
        total_interactions += interactions
        total_bond += bond
        if words > 0 or minutes > 0 or focus > 0:
            active_days += 1
        if bool(item.get("goal_done")):
            goal_days += 1
        if focus > 0:
            focus_days += 1
        if "night" in events:
            night_days += 1
        if "early" in events:
            early_days += 1
        if words > best_words:
            best_words = words
            best_day = str(item.get("date") or "")
        best_streak = max(best_streak, max(0, _safe_int(item.get("streak_days"))))
    return {
        "words": total_words,
        "minutes": total_minutes,
        "focus_minutes": total_focus,
        "active_days": active_days,
        "interactions": total_interactions,
        "bond_gain": total_bond,
        "goal_days": goal_days,
        "focus_days": focus_days,
        "night_days": night_days,
        "early_days": early_days,
        "best_words": best_words,
        "best_day": best_day,
        "best_streak": best_streak,
    }


def _detail_sentences(
    *,
    seed: int,
    name: str,
    words: int,
    minutes: int,
    focus_minutes: int,
    goal_done: bool,
    previous_words: int,
    returned: bool,
    streak_days: int,
    achievements: List[str],
    interactions: int,
    bond_gain: int,
    events: List[str],
    memories: Iterable[Mapping[str, Any]] | None,
) -> tuple[List[str], str, List[str]]:
    """拼出事实句与小事件，返回 (句子列表, 记忆标题, 关键词列表)。"""
    sentences: List[str] = []
    keywords: List[str] = []
    if minutes > 0 and words > 0:
        sentences.append(f"在书桌前坐了 {minutes} 分钟。")
    if focus_minutes > 0 and words > 0:
        sentences.append(_pick(_FOCUS_LINES, seed, 5).format(minutes=focus_minutes, name=name))
    if goal_done:
        sentences.append(_pick(_GOAL_LINES, seed, 7).format(name=name))
    if returned:
        sentences.append(_pick(_RETURN_LINES, seed, 8).format(name=name))
    elif words > 0 and previous_words > 0 and words > previous_words:
        sentences.append(
            _pick(_RISE_LINES, seed, 8).format(delta=words - previous_words, name=name)
        )
    if streak_days >= 3:
        lines = _STREAK_BIG_LINES if streak_days >= 7 else _STREAK_LINES
        sentences.append(_pick(lines, seed, 9).format(streak=streak_days, name=name))
    if achievements:
        sentences.append(
            _pick(_ACHIEVEMENT_LINES, seed, 10).format(
                title="」「".join(achievements[:2]), name=name
            )
        )
    if interactions > 0:
        sentences.append(
            _pick(_INTERACTION_LINES, seed, 11).format(
                count=interactions, bond=bond_gain, name=name
            )
        )
    memory_note = ""
    known = {value for value in achievements}
    known.update({"今日目标达成", "完成一次专注写作", "进化了！"})
    for item in memories or ():
        if not isinstance(item, Mapping):
            continue
        title = str(item.get("title") or "").strip()
        if title and title not in known:
            memory_note = title
            sentences.append(_MEMORY_LINE.format(title=title))
            break
    if "night" in events:
        sentences.append(_pick(_NIGHT_LINES, seed, 12).format(name=name))
    elif "early" in events:
        sentences.append(_pick(_EARLY_LINES, seed, 12).format(name=name))
    if any(flag in events for flag in ("weekend", "month_start", "month_end")):
        if "month_start" in events:
            sentences.append(_CALENDAR_LINES[1].format(name=name))
        elif "month_end" in events:
            sentences.append(_CALENDAR_LINES[2].format(name=name))
        elif "weekend" in events:
            sentences.append(_pick((_CALENDAR_LINES[0], _CALENDAR_LINES[3]), seed, 13).format(name=name))
    for key in events:
        label = _EVENT_KEYWORDS.get(key)
        if label and label not in keywords:
            keywords.append(label)
    return sentences, memory_note, keywords


def daily_entry(
    *,
    date_text: str,
    words: int = 0,
    minutes: int = 0,
    xp: int = 0,
    bond_gain: int = 0,
    interactions: int = 0,
    goal_done: bool = False,
    focus_minutes: int = 0,
    memories: Iterable[Mapping[str, Any]] | None = None,
    stage_name: str = "",
    sprite_name: str = "黄鼹鼠",
    streak_days: int = 0,
    previous_words: int = 0,
    focus_sessions: int = 0,
    achievements: Iterable[Any] | None = None,
    returned: bool = False,
    first_word_at: str = "",
    last_word_at: str = "",
    user_note: str = "",
    daily_event: Mapping[str, Any] | None = None,
    daily_task: Mapping[str, Any] | None = None,
    task_done: bool = False,
) -> dict:
    words = max(0, _safe_int(words))
    minutes = max(0, _safe_int(minutes))
    xp = max(0, _safe_int(xp))
    bond_gain = max(0, _safe_int(bond_gain))
    interactions = max(0, _safe_int(interactions))
    focus_minutes = max(0, _safe_int(focus_minutes))
    note_text = str(user_note or "").strip()[:120]
    event = dict(daily_event) if isinstance(daily_event, Mapping) else None
    task = dict(daily_task) if isinstance(daily_task, Mapping) else None
    task_done = bool(task_done and task)
    day = str(date_text or "")
    note_key = ""
    note_reaction_line = ""
    note_reaction = ""
    if note_text:
        note_key, note_reaction_line = note_reaction_for(day, note_text)
        note_reaction = note_reaction_label(note_key)
    streak_days = max(0, _safe_int(streak_days))
    previous_words = max(0, _safe_int(previous_words))
    name = str(sprite_name or "黄鼹鼠")
    achievement_titles = _achievement_titles(achievements)
    weekend, month_start, month_end, weekday = _weekday(day)
    first_hour = _hour_of(first_word_at)
    last_hour = _hour_of(last_word_at)
    night = last_hour is not None and (last_hour >= 22 or last_hour < 5)
    early = first_hour is not None and 5 <= first_hour < 7
    quiet = words <= 0 and focus_minutes <= 0
    focus_only = words <= 0 and focus_minutes > 0
    bucket = "quiet" if quiet else "focus_only" if focus_only else (
        "heavy" if words >= 1500 else "mid" if words >= 500 else "light"
    )
    events: List[str] = []
    if quiet:
        events.append("quiet")
    elif focus_only:
        events.append("focus")
    else:
        events.append(bucket)
    if focus_minutes > 0 and "focus" not in events:
        events.append("focus")
    if goal_done:
        events.append("goal")
    if streak_days >= 3:
        events.append("streak")
    if returned:
        events.append("return")
    elif words > 0 and previous_words > 0 and words > previous_words:
        events.append("rise")
    if achievement_titles:
        events.append("achievement")
    if interactions > 0:
        events.append("interaction")
    if weekend:
        events.append("weekend")
    if month_start:
        events.append("month_start")
    if month_end:
        events.append("month_end")
    if night:
        events.append("night")
    if early:
        events.append("early")
    seed_parts = [
        day,
        str(words),
        str(minutes),
        str(focus_minutes),
        str(interactions),
        str(streak_days),
        str(focus_sessions),
        stage_name,
        ",".join(events),
    ]
    if note_text:
        seed_parts.append(f"note:{note_text}")
    if event:
        seed_parts.append(f"event:{event.get('key', '')}")
    if task:
        seed_parts.append(f"task:{task.get('key', '')}:{int(task_done)}")
    seed = _seed("|".join(seed_parts))
    if quiet:
        title_pool = list(_ZERO_TITLES)
    elif focus_only:
        title_pool = list(_FOCUS_ONLY_TITLES)
    else:
        title_pool = list({
            "light": _LIGHT_TITLES,
            "mid": _MID_TITLES,
            "heavy": _HEAVY_TITLES,
        }[bucket])
        if goal_done:
            title_pool += list(_GOAL_TITLES)
        if focus_minutes > 0:
            title_pool += list(_FOCUS_TITLES)
        if streak_days >= 3:
            title_pool += list(_STREAK_TITLES)
        if achievement_titles:
            title_pool += list(_ACHIEVE_TITLES)
        if returned:
            title_pool += list(_RETURN_TITLES)
    title = _pick(title_pool, seed, 0).format(name=name, streak=streak_days)

    if quiet:
        body = _pick(_ZERO_BODIES, seed, 1).format(name=name)
        extra: List[str] = []
        if interactions > 0:
            extra.append(
                _pick(_INTERACTION_LINES, seed, 11).format(
                    count=interactions, bond=bond_gain, name=name
                )
            )
        if achievement_titles:
            extra.append(
                _pick(_ACHIEVEMENT_LINES, seed, 10).format(
                    title="」「".join(achievement_titles[:2]), name=name
                )
            )
        memory_note = ""
        for item in memories or ():
            if not isinstance(item, Mapping):
                continue
            title_text = str(item.get("title") or "").strip()
            if title_text and title_text not in ("今日目标达成", "完成一次专注写作", "进化了！"):
                memory_note = title_text
                extra.append(_MEMORY_LINE.format(title=memory_note))
                break
        body = " ".join([body, *extra, _stage_closing(stage_name, seed, 2).format(name=name)])
        sentences: List[str] = []
    else:
        if focus_only:
            opening = _pick(_FOCUS_ONLY_OPENINGS, seed, 1).format(
                name=name, focus_minutes=focus_minutes
            )
        else:
            opening = _pick(_WRITING_OPENINGS[bucket], seed, 1).format(name=name, words=words)
        details, memory_note, keywords = _detail_sentences(
            seed=seed,
            name=name,
            words=words,
            minutes=minutes,
            focus_minutes=focus_minutes,
            goal_done=goal_done,
            previous_words=previous_words,
            returned=returned,
            streak_days=streak_days,
            achievements=achievement_titles,
            interactions=interactions,
            bond_gain=bond_gain,
            events=events,
            memories=memories,
        )
        body = " ".join(
            part
            for part in [opening, *details, _stage_closing(stage_name, seed, 2).format(name=name)]
            if part
        )
        sentences = details
    if quiet:
        matching = [
            label for key in events if (label := _EVENT_KEYWORDS.get(key))
        ]
        keywords = []
        for label in matching:
            if label not in keywords:
                keywords.append(label)
    if focus_minutes > 0 and words > 0 and "专注" not in body:
        body += f" 今天还陪着你专注了 {focus_minutes} 分钟。"
    extra_parts: List[str] = []
    if note_text:
        reaction = note_reaction_line
        extra_parts.append(
            f"昨天你留给{name}的话是「{note_text}」。{name}听完，{reaction}"
        )
    if event:
        event_title = str(event.get("title") or "").strip()
        event_diary = str(event.get("diary") or "").strip()
        try:
            event_diary = event_diary.format(name=name)
        except (KeyError, ValueError):
            pass
        if event_title or event_diary:
            extra_parts.append(
                "今天的小事件："
                + (f"「{event_title}」。" if event_title else "")
                + event_diary
            )
    if task:
        task_title = str(task.get("title") or "").strip()
        task_line = str(task.get("done_line" if task_done else "line") or "").strip()
        if task_title or task_line:
            extra_parts.append(
                "今日小任务："
                + (f"「{task_title}」。" if task_title else "")
                + ("完成啦！" if task_done else "")
                + task_line
            )
    if extra_parts:
        body += " " + " ".join(part for part in extra_parts if part)
    stage_label = str(stage_name or "")
    stamp = f"{name} · {stage_label}" if stage_label else name
    return {
        "date": day,
        "kind": "day",
        "title": title,
        "body": body,
        "user_note": note_text,
        "note_reaction": note_reaction,
        "daily_event": event,
        "daily_task": task,
        "task_done": task_done,
        "words": words,
        "minutes": minutes,
        "xp": xp,
        "focus_minutes": focus_minutes,
        "focus_sessions": max(0, _safe_int(focus_sessions)),
        "interactions": interactions,
        "bond_gain": bond_gain,
        "goal_done": bool(goal_done),
        "streak_days": streak_days,
        "previous_words": previous_words,
        "events": events,
        "keywords": keywords[:3],
        "memory_note": memory_note,
        "achievements": achievement_titles[:3],
        "stage_name": stage_label,
        "sprite_name": name,
        "stamp": stamp,
        "weekday": weekday,
        "has_sentences": sentences,
    }


def weekly_letter(
    *,
    week_start: str,
    days: Iterable[Mapping[str, Any]],
    sprite_name: str = "黄鼹鼠",
    stage_name: str = "",
    user_reply: str = "",
) -> dict:
    day_list = [item for item in days if isinstance(item, Mapping)]
    summary = _summarize_days(day_list)
    name = str(sprite_name or "黄鼹鼠")
    reply_text = str(user_reply or "").strip()[:160]
    try:
        start = datetime.strptime(week_start, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        start = date.today()
    end = start + timedelta(days=6)
    start_text = start.isoformat()
    end_text = end.isoformat()
    seed = _seed(
        "|".join([
            start_text,
            str(summary["words"]),
            str(summary["active_days"]),
            str(summary["focus_minutes"]),
            str(summary["interactions"]),
            str(summary["goal_days"]),
            stage_name,
        ])
    )
    title = _pick(_WEEK_TITLES, seed, 0).format(
        start=_human_date(start_text), end=_human_date(end_text), name=name
    )
    keywords: List[str] = []
    if summary["active_days"] >= 5:
        keywords.append("daily")
    if summary["focus_minutes"] > 0:
        keywords.append("focus")
    if summary["goal_days"] > 0:
        keywords.append("goal")
    if summary["best_words"] >= 1500 or summary["words"] >= 5000:
        keywords.append("heavy")
    if summary["night_days"] > 0:
        keywords.append("night")
    if summary["early_days"] > 0:
        keywords.append("early")
    if summary["interactions"] >= 3:
        keywords.append("interaction")
    if summary["active_days"] == 0 and summary["interactions"] == 0:
        keywords = ["quiet"]
    if not keywords:
        keywords.append("steady")
    keyword_labels = []
    for key in keywords[:3]:
        options = _WEEK_KEYWORDS.get(key, ("慢慢生长",))
        keyword_labels.append(_pick(options, seed, len(keyword_labels)))
    greeting = _pick(_WEEK_GREETINGS.get(_stage_key(stage_name), _WEEK_GREETINGS["幼年期"]), seed, 1).format(name=name)
    paragraphs: List[str] = [greeting]
    has_activity = summary["words"] > 0 or summary["focus_minutes"] > 0 or summary["active_days"] > 0
    if has_activity:
        stats = [f"这一周你写下了 {summary['words']} 个字，动笔 {summary['active_days']} 天"]
        if summary["minutes"] > 0:
            stats.append(f"累计在书桌前 {summary['minutes']} 分钟")
        if summary["focus_minutes"] > 0:
            stats.append(f"专注写作 {summary['focus_minutes']} 分钟")
        if summary["goal_days"] > 0:
            stats.append(f"有 {summary['goal_days']} 天达成每日目标")
        paragraphs.append("，".join(stats) + f"。{name}把这一周的字句都夹进了书页里。")
    else:
        paragraphs.append(
            "这一周书桌安安静静的，没有新字，也没有关系。"
            f"{name}晒了晒太阳，把叶子养得绿绿的，等你想写的时候再一起出发。"
        )
    if reply_text:
        paragraphs.append(
            f"上一封信里你写道：「{reply_text}」。{name}把这句话读了两遍，"
            "认真地收进了书页最里面——被回应的感觉，让它这一周都暖暖的。"
        )
    if summary["best_day"] and summary["best_words"] > 0:
        paragraphs.append(
            f"写得最多的一天是 {_human_date(summary['best_day'])}，有 {summary['best_words']} 个字。"
        )
    if summary["best_streak"] >= 3:
        paragraphs.append(f"这一周里最长连续写了 {summary['best_streak']} 天，书页已经连成一条小路。")
    highlight = ""
    highlight_title = ""
    for item in day_list:
        memory = str(item.get("memory_note") or "").strip()
        if memory:
            highlight = f"{_human_date(str(item.get('date') or ''))} 的那件小事：{memory}。"
            highlight_title = memory
            break
    if not highlight:
        for item in day_list:
            titles = _achievement_titles(item.get("achievements") if isinstance(item, Mapping) else None)
            if titles:
                highlight = f"这一周还解锁了「{titles[0]}」，{name}把它收进了纪念册。"
                highlight_title = titles[0]
                break
    if highlight:
        paragraphs.append(f"还记得{highlight}" if not highlight.startswith("这一周") else highlight)
    if summary["interactions"] > 0:
        paragraphs.append(
            f"这一周我们还互动了 {summary['interactions']} 次，默契悄悄多了 {summary['bond_gain']} 分。"
        )
    paragraphs.append(f"这周的关键词是「{keyword_labels[0]}」。")
    paragraphs.append(
        _pick(
            _WEEK_PROMISES.get(_stage_key(stage_name), _WEEK_PROMISES["幼年期"]),
            seed,
            2,
        ).format(name=name)
    )
    stage_label = str(stage_name or "")
    stamp = f"{name} · {stage_label}" if stage_label else name
    return {
        "week_start": start_text,
        "week_end": end_text,
        "kind": "week",
        "title": title,
        "body": "\n".join(paragraphs),
        "user_reply": reply_text,
        "words": summary["words"],
        "minutes": summary["minutes"],
        "focus_minutes": summary["focus_minutes"],
        "active_days": summary["active_days"],
        "interactions": summary["interactions"],
        "bond_gain": summary["bond_gain"],
        "goal_days": summary["goal_days"],
        "focus_days": summary["focus_days"],
        "best_words": summary["best_words"],
        "best_day": summary["best_day"],
        "best_streak": summary["best_streak"],
        "keywords": keyword_labels,
        "keyword": keyword_labels[0] if keyword_labels else "",
        "highlight": highlight_title,
        "stage_name": stage_label,
        "sprite_name": name,
        "stamp": stamp,
        "days": [
            {
                "date": str(item.get("date") or ""),
                "words": _safe_int(item.get("words")),
                "minutes": _safe_int(item.get("minutes")),
                "focus_minutes": _safe_int(item.get("focus_minutes")),
                "goal_done": bool(item.get("goal_done")),
                "events": list(item.get("events") or []),
            }
            for item in day_list
        ],
    }


def _valid_day(value: str) -> bool:
    try:
        datetime.strptime(value, "%Y-%m-%d")
    except (TypeError, ValueError):
        return False
    return True
