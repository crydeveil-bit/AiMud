"""《失物招领》：独立有限菜单。章节由 World 主线与档案解锁，可随时重读。"""

from dataclasses import dataclass

from aimud.contracts.meta import World

ANCHORS = ("无人值守的寄存处", "铜号牌", "钟楼")


@dataclass(frozen=True, slots=True)
class Chapter:
    title: str
    milestone: int
    anchor: str
    text: str
    recognized: str
    choices: tuple[tuple[str, int], ...]


# 只读支线可往返，选择不改变世界账本。-1 返回主神空间。
CHAPTERS = (
    Chapter(
        "寄存处",
        0,
        ANCHORS[0],
        "长椅下有一张取物单。窗里空无一人，单子却还带着手温。",
        "你认出档案上的寄存处。那扇紧闭的窗今天开了一条缝。",
        (("拿起取物单", 1), ("查看铜牌", 2), ("沿楼梯上楼", 4)),
    ),
    Chapter(
        "无人领取",
        0,
        ANCHORS[1],
        "存根上写着「失主本人」。物品一栏印的却是你的姓名。",
        "档案里见过的铜牌压在存根上，缺角恰好对齐印章。",
        (("翻到背面", 2), ("敲窗", 3)),
    ),
    Chapter(
        "两面",
        1,
        ANCHORS[1],
        "纸背粘着半枚铜牌。合拢手掌，远处传来一声钟响。",
        "两张拓印相接，露出藏在铜牌中央的门牌号。",
        (("按门牌敲窗", 3), ("循声上楼", 4)),
    ),
    Chapter(
        "交班",
        1,
        ANCHORS[0],
        "玻璃上映着穿制服的你。倒影把食指竖在唇前，指向天花板。",
        "档案里记着那套制服的样式。袖口处的补丁今天才缝上。",
        (("走上楼梯", 4), ("回看存根", 1)),
    ),
    Chapter(
        "停摆",
        2,
        ANCHORS[2],
        "钟摆停了。绳索另一端没入一只锁着的行李箱。",
        "钟楼的图纸上没有这只箱子。箱盖上却有同样的钟面。",
        (("拉绳", 5), ("试开箱锁", 6)),
    ),
    Chapter(
        "应答",
        2,
        ANCHORS[2],
        "你只拉了一次。楼下响了两次，第二声来自玻璃后面。",
        "第二声正是档案录音中被当成杂音的那一下。",
        (("循着回声下楼", 3), ("松开绳子", 6)),
    ),
    Chapter(
        "归还",
        3,
        ANCHORS[1],
        "箱里整齐地摆着半枚又半枚铜牌。只有一个凹槽空着。",
        "你把拓印按进空槽，所有缺口都朝向窗边。",
        (("放回铜牌", 7), ("重新合上箱子", 4)),
    ),
    Chapter(
        "夜班",
        3,
        ANCHORS[0],
        "取物窗内多了一把椅子。有人隔着玻璃递给你一张温热的单子。",
        "档案末尾那行签名终于清晰。你在交班簿上为下一个名字留了空。",
        (("把单子递回去", 0),),
    ),
)


@dataclass(frozen=True, slots=True)
class Story:
    node: int = 0

    def screen(self, world: World) -> tuple[str, tuple[tuple[str, int], ...]]:
        if not 0 <= self.node < len(CHAPTERS) or CHAPTERS[self.node].milestone > world.main_arc:
            raise ValueError("章节尚未解锁")
        chapter = CHAPTERS[self.node]
        known = any(chapter.anchor in entry.world_anchors for entry in world.codex)
        text = chapter.recognized if known else chapter.text
        options = tuple(
            (label, n) for label, n in chapter.choices if CHAPTERS[n].milestone <= world.main_arc
        )
        return f"《失物招领》 · {chapter.title}\n{text}", (*options, ("离开寄存处", -1))

    def choose(self, world: World, number: int) -> "Story|None":
        _, options = self.screen(world)
        if not 1 <= number <= len(options):
            raise ValueError("无效选项")
        target = options[number - 1][1]
        return Story(target) if target >= 0 else None
