"""可收集的六册勋章：每一本记住一种只发生一次的瞬间。

纯数据留在规则文件旁边，精灵界面、日记与旧账迁移都从这里取册名、
徽记和文案，避免同一枚勋章在三个地方长出不同的名字。
"""

from __future__ import annotations

from typing import Any, Dict, Tuple

MEDAL_BOOKS: Tuple[Dict[str, str], ...] = (
    {"id": "chapters", "title": "第一笔", "note": "开始时的小勇气", "ribbon": "纸角", "color": "#D9A54D"},
    {"id": "reflections", "title": "纸上风景", "note": "字里长出的东西", "ribbon": "松枝", "color": "#849E6E"},
    {"id": "windows", "title": "一天里", "note": "四盏不同的灯", "ribbon": "小窗", "color": "#7898AB"},
    {"id": "footsteps", "title": "老地方", "note": "走回来才有的默契", "ribbon": "脚印", "color": "#B68977"},
    {"id": "drawers", "title": "抽屉深处", "note": "它认真保管的小东西", "ribbon": "钥匙孔", "color": "#9D8CB0"},
    {"id": "keepsakes", "title": "它的物件柜", "note": "押金换来的小收藏", "ribbon": "浪花", "color": "#CB9077"},
)

MEDALS: Tuple[Dict[str, Any], ...] = (
    # 第一册 · 开始时的小勇气
    {"id": "first_dot", "book": "chapters", "title": "蛋壳小裂缝", "glyph": "spot", "desc": "第一次敲出的墨点，足够让壳里探出一点光。",
     "hint": "写下第一段新文字。", "memory": "壳里亮了一小块。原来第一句话没有想象中那么重。", "sprite": "墨点很小，壳里的光一下就漏出来了！"},
    {"id": "first_page", "book": "chapters", "title": "平整的第一页", "glyph": "page", "desc": "第一天写下新字，纸页愿意留下这页。",
     "hint": "任意一天写下新文字。", "memory": "它把耳朵贴在纸边，听见了今晚的第一声落笔。", "sprite": "我听见笔尖点过纸啦。今天的第一页，翻过去了！"},
    {"id": "first_hundred", "book": "chapters", "title": "一小团勇气", "glyph": "quill", "desc": "累计一百个新字，够它抱满怀。",
     "hint": "累计新增 100 字。", "memory": "它把新写的字团成一小团，抱在胸前，像抱着一颗刚捡到的墨果。", "sprite": "一百个字！刚好能抱满怀，我替你抱住了。"},
    {"id": "first_saved", "book": "chapters", "title": "同一页的晚安", "glyph": "bookmark", "desc": "一天里两次写下新字，给这一页留一对小纸角。",
     "hint": "同一天新增字数两次越过阶段（10 字、50 字、100 字、200 字及以上）。", "memory": "合上页角前它看了一眼时钟：跨过下一个字数驿站时，你还在认真往下写。", "sprite": "书签夹好了。原来你一直写着，写着写着又攒下了一点。"},
    {"id": "first_finish", "book": "chapters", "title": "第一次的句号", "glyph": "bell", "desc": "完整守完第一次专注，时间转完一整圈。",
     "hint": "完成一次全部计划时长的专注。", "memory": "沙漏里的最后一点细沙落下来时，它把背上的小背包系紧了一点。", "sprite": "时间一整圈都走完啦！这一颗墨果是给守约定的人的。"},
    {"id": "first_inkdrop", "book": "chapters", "title": "一滴新墨", "glyph": "drop", "desc": "第一次用专注换到墨果，弹珠掉了出来。",
     "hint": "第一次完成专注并得到墨果。", "memory": "专注结束的叮声里，桌上多了一颗小小的墨果。它认真地数了三遍。", "sprite": "快看，我说对了——认真坐着，墨果也会自己滚过来。"},
    # 第二册 · 字里长出的东西
    {"id": "thousand_seed", "book": "reflections", "title": "千字小树", "glyph": "leaf", "desc": "累计写作 1,000 字，叶片第一次伸过肩膀。",
     "hint": "累计新增 1,000 字。", "memory": "它踮起脚，摘下一片新叶看背面——原来千字能把一个小影子抬高这么一点。", "sprite": "这棵小树是我替你看的，它悄悄长高了一截。"},
    {"id": "ten_thousand_forest", "book": "reflections", "title": "万字森林", "glyph": "sprout", "desc": "累计写作 10,000 字，远处终于能看见一排树。",
     "hint": "累计新增 10,000 字。", "memory": "一段时间攒下来的字，像一条被露水打湿的小路。它回头找，已看不见起点。", "sprite": "走到这里就没法一眼望到底啦。这一路的树苗都在等你。"},
    {"id": "chapter_companion", "book": "reflections", "title": "一本书的朋友", "glyph": "book", "desc": "在同一份文档里累计新增 1,000 字。",
     "hint": "单份文档累计新增 1,000 字。", "memory": "它翻到那份写满了的文档，指尖沿着边框走，像摸一本自己陪出来的书。", "sprite": "这一本我认得！每一页边角，我都替你按平过了。"},
    {"id": "two_books", "book": "reflections", "title": "两本不在同一摞的书", "glyph": "scroll", "desc": "两个不同的文档各新增 500 字，给它们各留一枚书签。",
     "hint": "两份不同的文档各新增 500 字。", "memory": "两个叠好的纸角立在桌上。它很小心，没把左边这本的墨香落在右边。", "sprite": "这里有两条不同的路。我都没走岔，给你各摆了一只纸鹤。"},
    {"id": "gentle_goal", "book": "reflections", "title": "够得着的小山坡", "glyph": "sun", "desc": "当天的确有新字，但离目标还差一点——也照样是一段往上走的路。",
     "hint": "某天新增字数达到所选日目标的六成，却未达成目标。", "memory": "天色暗下来前，它在那一段差一点的坡上放下了一个小墨点，说明你没白走。", "sprite": "今天没到山顶也没关系。我只看见，你在坡上往前站了一步。"},
    {"id": "returned_ink", "book": "reflections", "title": "回到句号的纸角", "glyph": "feather", "desc": "过了一天，再次在同一份文档里留下新字。",
     "hint": "在写过的文档上，隔日再新增文字。", "memory": "空出了一夜的纸角多出一行新字。它轻轻把旧句号按住，没催你改。", "sprite": "你看，昨天留下的那个句号，今天多了一个朋友。"},
    # 第三册 · 一天里的四盏灯
    {"id": "dawn_ink", "book": "windows", "title": "清晨的窗", "glyph": "window", "desc": "天亮前后，写下这天的第一句。",
     "hint": "在清晨 5:00–8:59 写下当天的第一段新字。", "memory": "窗纸还透着浅蓝，它揉揉眼睛，先把你的第一行念了一遍。", "sprite": "早晨的第一行，我替你读给还没睡醒的窗听了。"},
    {"id": "morning_window", "book": "windows", "title": "上午的光", "glyph": "lamp", "desc": "上午一段完整的专注，像把光分进一只小瓶。",
     "hint": "在 9:00–11:59 完成一段专注。", "memory": "上午的窗边有一条亮亮的线，它在光线里守到最后一声铃响。", "sprite": "上午的光今天准时来了，我替你装了一小瓶。"},
    {"id": "afternoon_page", "book": "windows", "title": "午后的纸页", "glyph": "sunrise", "desc": "下午写下一段新字，纸页开始微微发暖。",
     "hint": "在 12:00–17:59 写下当天第一段新字。", "memory": "下午的纸被日头烘得暖暖的，它拿旧书签挡了一会儿光，又低头写字。", "sprite": "下午的纸是暖的。我往北边挪了挪，没挡住你的光。"},
    {"id": "dusk_drop", "book": "windows", "title": "傍晚的灯芯", "glyph": "moon", "desc": "黄昏写下新字，它把灯芯拨亮了一点。",
     "hint": "在 18:00–21:59 写下一天里的新字。", "memory": "傍晚的屋外慢慢收起了颜色，它把灯挪近了一寸，替你罩住半边光。", "sprite": "天凉了，我给灯芯多拨亮一丁点。放心，不晃眼。"},
    {"id": "night_lamp", "book": "windows", "title": "一盏小夜灯", "glyph": "stars", "desc": "夜里写下新字。它只把灯留着，不催晚安。",
     "hint": "在 22:00–23:59 写下新字。", "memory": "夜里字迹显得格外安静。它踮着脚把灯罩转向纸面，没去碰窗外的月光。", "sprite": "灯替你挡了一下夜风。写完这句，记得也歇一歇。"},
    {"id": "last_page", "book": "windows", "title": "灯还亮着", "glyph": "key", "desc": "凌晨仍有人写字，它把这一盏灯也算成今晚的纪念。",
     "hint": "在 0:00–4:59 写下新字。", "memory": "夜已经翻过一页，它趴在灯脚边，闻见纸上的新墨，又把睡觉往旁边推了推。", "sprite": "这么晚还有灯呀？我陪你把这页收尾，不催你睡。"},
    # 第四册 · 走回来才有的默契
    {"id": "streak_3", "book": "footsteps", "title": "第三天的小路", "glyph": "footprints", "desc": "连续 3 天写下不少于 50 字，脚印渐渐能排成一条线。",
     "hint": "连续 3 天每天新增至少 50 字。", "memory": "今天它走同一条小路回来，鞋边多了三颗小小的泥点子。", "sprite": "三颗泥点，三天脚印。嘿，这次我没走岔。"},
    {"id": "streak_7", "book": "footsteps", "title": "书页的一周", "glyph": "calendar", "desc": "连续 7 天写作不少于 50 字，书脊上多了一圈年轮。",
     "hint": "连续 7 天每天新增至少 50 字。", "memory": "七页不同日子的纸叠成薄薄一册。它把发皱的纸边一张一张捋平，才放心收好。", "sprite": "七张纸页里都有你的字，每一张都愿意跟我做邻居。"},
    {"id": "streak_14", "book": "footsteps", "title": "半册小径", "glyph": "map", "desc": "连续 14 天写作不少于 50 字，已经能画出半册地图。",
     "hint": "连续 14 天每天新增至少 50 字。", "memory": "十四天走出的岔路印在地图上，它画到一半，特意把回家的那条路也标粗了。", "sprite": "半册地图快画完了。我们走得越来越熟，连回家都不会迷路。"},
    {"id": "streak_30", "book": "footsteps", "title": "满月的心跳", "glyph": "compass", "desc": "连续 30 天写作不少于 50 字，月光把纸上的脚印照亮。",
     "hint": "连续 30 天每天新增至少 50 字。", "memory": "月亮满盈的那晚，它数着窗口里新添的字，数到手指都困了。", "sprite": "整整一个月，这些字真像月光一样，把冷清处也照亮了。"},
    {"id": "another_hour", "book": "footsteps", "title": "另一时辰的纸", "glyph": "hourglass", "desc": "在不同小时里写下新字，这一天多出一扇窗。",
     "hint": "在一天里的第二个不同钟点写下新字。", "memory": "这次写字的钟点和上次不同，它认真看了看窗外，像用新的记号在地图上做了个圈。", "sprite": "今天换了一个时辰的记录！地图上新多了一枚圆圆的小记号。"},
    {"id": "another_day", "book": "footsteps", "title": "第三天的新句号", "glyph": "stack", "desc": "在第三个不同日期写下新字，你已攒出三天纸页。",
     "hint": "在三个不同的日期各写过新字。", "memory": "三片纸角来自三天，排成一小摞；它一片片点过，才承认今天已经不是第一次了。", "sprite": "三天三片纸，都写着你的名字。我只是数了数，可一次都没数错。"},
    # 第五册 · 抽屉深处的小东西
    {"id": "first_pet", "book": "drawers", "title": "一只不听话的尾巴", "glyph": "heart", "desc": "第一次摸摸头，壳震了一下，尾巴却诚实。",
     "hint": "第一次摸摸头。", "memory": "头顶忽然被轻轻揉了一下，壳里像弹出一朵小浪花；它嘴上不说，尾巴卷了一圈。", "sprite": "摸、摸一下就摸一下……我才没有摇尾巴。是风吹的。"},
    {"id": "first_handshake", "book": "drawers", "title": "掌心的小声", "glyph": "hand", "desc": "第一次举手击掌，两只手隔空碰出清脆一声。",
     "hint": "第一次举手击掌。", "memory": "它把短短的小手举得高高的，掌心碰上去，像多了一枚看不见的小印章。", "sprite": "啪！说好了，这就是我们一起开始做事的暗号。"},
    {"id": "first_errand", "book": "drawers", "title": "递来的书签", "glyph": "ribbon", "desc": "第一次递橡皮，它认真递给下一位写字的你。",
     "hint": "第一次递橡皮。", "memory": "刚写错的地方有一点皱，它捧着橡皮立在那儿，认认真真等你走过来。", "sprite": "这块橡皮借你用一下。写坏了没什么，擦淡一点，我们再写。"},
    {"id": "first_reading", "book": "drawers", "title": "书页之间的人", "glyph": "lens", "desc": "第一次陪读，它在书旁安静地坐下。",
     "hint": "第一次陪读。", "memory": "你翻页的那声轻响很小。它却把最舒服的那块小垫子挪出来，悄悄和你排在同一行。", "sprite": "我坐这儿，不盖住你的书，也不挡着窗上的光。"},
    {"id": "first_note", "book": "drawers", "title": "夹在明天的便签", "glyph": "note", "desc": "第一次在日记里留下给明天的话，字条压进了书页。",
     "hint": "第一次给今天的小精灵留一句话。", "memory": "纸上的今天有了你的笔迹。它没急着拆，只把一角压平，等明天的风来帮忙翻。", "sprite": "我收好了，明天这个时候再拆。今天你先不用等。"},
    {"id": "first_reply", "book": "drawers", "title": "纸鹤的回信", "glyph": "envelope", "desc": "第一次回复周信，纸角多了一道回程的折痕。",
     "hint": "第一次回复周信。", "memory": "信封翻过身，背面多了你的一行字。它贴近听了听，才舍得把折痕对齐。", "sprite": "这回轮到我在下周的信尾等你的下一句啦。"},
    # 第六册 · 它收着的小收藏
    {"id": "first_feed", "book": "keepsakes", "title": "果香指印", "glyph": "fruit", "desc": "第一次喂墨果，它嘴边沾了一圈甜甜的墨香。",
     "hint": "第一次喂墨果。", "memory": "墨果被小心捧起来，先闻了闻，再认真咬第一口。桌角留下了一枚深紫色的小指印。", "sprite": "唔、这不是我偷吃，是第一口甜味自己滚到舌尖的！"},
    {"id": "first_nap", "book": "keepsakes", "title": "半张瞌睡毯", "glyph": "cushion", "desc": "第一次哄它睡，披风轻轻搭成了半个被角。",
     "hint": "第一次哄睡。", "memory": "它昨天还在壳里，今天却肯把整个午后的影子摊成小小的一床毯，交给你收着。", "sprite": "你在旁边写字，我搭一小会儿毯子。轻轻翻页就好了。"},
    {"id": "first_highfive", "book": "keepsakes", "title": "清脆一声", "glyph": "star", "desc": "一场击掌结束后，它把手心的墨点藏进小盒子，替下次存着响动。",
     "hint": "同一天成功举手击掌两次（每次间隔至少 8 秒）。", "memory": "两次小小的击掌声变成了一个轻快的回声。它把手心合起来，认真认下这个新暗号。", "sprite": "听见了吗？第一下是打招呼，第二下就成了我们自己的小暗号！"},
    {"id": "ten_games", "book": "keepsakes", "title": "几枚歪斜的脚印", "glyph": "ball", "desc": "陪你玩了十次，两只短脚在地上踩出几枚圆润的小印子。",
     "hint": "累计成功一起玩 10 次。", "memory": "玩得太开心，两只短脚在地上踩出台阶似的印子，它挑了几枚圆润的收了起来。", "sprite": "别嫌歪呀，我每次跟你玩，落脚的地方都不一样。"},
    {"id": "ten_rests", "book": "keepsakes", "title": "几句不同的梦话", "glyph": "ticket", "desc": "陪你歇了十回，每次醒来都记得一个不一样的梦。",
     "hint": "累计成功被哄睡 10 次（每日从睡着到叫醒算一次）。", "memory": "几次梦境的小票根叠成一摞，它说下次还要留一张，去看更远的地方。", "sprite": "每次你想歇一歇，我都把梦收好了。十张小票根，我一回也没数错。"},
    {"id": "ten_erasers", "book": "keepsakes", "title": "手心的几点尘", "glyph": "pencil", "desc": "接了十次橡皮，掌纹里留下一点认真擦过字的小印子。",
     "hint": "累计成功递橡皮 10 次。", "memory": "几个小灰尘点围成一圈，像一张从来没写完的草稿。它认真吹了吹，又把手心合上。", "sprite": "这些都是想再写一句时留下的小印子，我把它们收进同一个盒子里啦。"},
)

BOOK_BY_ID: Dict[str, Dict[str, str]] = {book["id"]: book for book in MEDAL_BOOKS}
MEDAL_BY_ID: Dict[str, Dict[str, Any]] = {medal["id"]: medal for medal in MEDALS}
