"""主神空间。菜单只选择命令，写操作统一通过一个 Store 顺序提交。"""

from __future__ import annotations

import secrets
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

from aimud.contracts.config import REQUIREMENT_TAGS
from aimud.contracts.constants import E_MAX, SEED_MAX
from aimud.contracts.enums import ScaleTier
from aimud.contracts.freeze import ScenarioLoadError
from aimud.contracts.meta import HeirSpec, Loadout, Profile, SettlementSummary, rating
from aimud.contracts.play import PlayPackage
from aimud.meta import operations
from aimud.meta.eligibility import LEGACY_GUESS
from aimud.meta.settlement import HeirRequired
from aimud.meta.store import Store
from aimud.meta.story import Story
from aimud.runtime.game import ENDING_NAMES, TIER_NAMES, play_session


def utc_now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def recommendations(
    packages: Sequence[PlayPackage], profile: Profile, difficulty: str = ""
) -> list[PlayPackage]:
    level = rating(profile)
    choices = [p for p in packages if not difficulty or p.play.meta.difficulty.value == difficulty]
    return sorted(
        choices, key=lambda p: (abs(int(p.play.meta.difficulty.value[1]) - level), p.play.meta.id)
    )


class Hub:
    def __init__(
        self,
        store: Store,
        root: Path,
        *,
        input_fn: Callable[[str], str] = input,
        output_fn: Callable[[str], None] = print,
        clock: Callable[[], str] = utc_now,
        seed: int | None = None,
    ) -> None:
        self.store = store
        self.root = root
        self.ask = input_fn
        self.show = output_fn
        self.clock = clock
        self.seed = seed
        self.current: str | None = None

    def select(self, title: str, choices: Sequence[str]) -> int:
        self.show(title)
        if not choices:
            raise ValueError("暂无可选项目")
        for i, label in enumerate(choices, 1):
            self.show(f"{i}. {label}")
        raw = self.ask("> ").strip()
        if raw in ("0", "返回"):
            raise ValueError("已返回")
        if not raw.isdecimal() or not 1 <= int(raw) <= len(choices):
            raise ValueError("请输入菜单编号")
        return int(raw) - 1

    def spec(self) -> HeirSpec:
        name = self.ask("调查员姓名 > ").strip()
        if not name:
            raise ValueError("姓名不能为空")
        config = self.store.config
        presets = config.backgrounds
        background = None
        values = tuple(
            1 + int(i < config.NEW_CHARACTER_POINTS) for i in range(len(REQUIREMENT_TAGS))
        )
        if presets:
            n = self.select(
                "调查员背景", ["自行配点", *(f"{b.name} · {b.description}" for b in presets)]
            )
            if n:
                spec = presets[n - 1]
                background = spec.id
                values = tuple(1 + d for d in spec.proficiency_delta)
        self.show(" / ".join(t.name for t in REQUIREMENT_TAGS))
        self.show(
            f"当前配点 {' '.join(map(str, values))}。"
            f"基础各 1，另分配 {config.NEW_CHARACTER_POINTS} 点。"
        )
        raw = self.ask("输入八项最终熟练度，空格分隔。回车保留 > ").strip()
        if raw:
            values = tuple(map(int, raw.split()))
        return HeirSpec.model_validate(
            dict(
                profile_id=secrets.token_hex(12),
                name=name,
                created_at=self.clock(),
                background=background,
                proficiency=values,
            ),
            context={"config": config},
        )

    def create(self) -> None:
        spec = self.spec()
        mode = self.select(
            f"高压模式下，侵蚀达到 {E_MAX} 时调查员将永久退场。", ["普通模式", "高压模式"]
        )
        self.store.commit(
            operations.create_profile(
                self.store.world, spec, self.store.config, hardcore=bool(mode)
            )
        )
        self.current = spec.profile_id

    def profile(self) -> Profile:
        profiles = self.store.world.profiles
        if not profiles:
            raise ValueError("请先创建调查员")
        if self.current is None:
            self.current = profiles[0].profile_id
        return next(p for p in profiles if p.profile_id == self.current)

    def finish(self, p: Profile, *, abandon: bool, missing: bool = False) -> None:
        now = self.clock()

        def submit(heir: HeirSpec | None) -> SettlementSummary:
            if missing:
                return self.store.finish_missing(p.profile_id, settled_at=now, heir=heir)
            return self.store.finish(p.profile_id, abandon=abandon, settled_at=now, heir=heir)

        try:
            summary = submit(None)
        except HeirRequired:
            self.show("侵蚀已到极限。请为退场的调查员指定继承人。")
            heir = self.spec()
            summary = submit(heir)
            self.current = heir.profile_id
        self.receipt(summary)

    def receipt(self, summary: SettlementSummary) -> None:
        if summary.reason:
            self.show(summary.reason)
        self.show(f"结算完成 · 积分 {summary.points_delta:+d} · 侵蚀 {summary.erosion_delta:+d}")
        if summary.items_gained:
            self.show(f"本次带出 {len(summary.items_gained)} 件物品。")

    def play(self, p: Profile, package: PlayPackage | None = None) -> None:
        pid = p.profile_id
        if p.active_run:
            if not self.store.run_path(p.active_run).exists():
                self.show("局存档缺失。可以先恢复原文件。按放弃结清将失踪并可能遗失一件携带物。")
                if self.ask("输入「确认放弃」结清，回车保留锁 > ").strip() == "确认放弃":
                    self.finish(p, abandon=True, missing=True)
                return
            save = self.store.load(pid)
            if package is not None and package.sha256 != save.package_sha256:
                raise ValueError("该调查员已有另一场调查未完成")
            package = next(
                pkg for pkg in self.store.packages.values() if pkg.sha256 == save.package_sha256
            )
            if save.settled_at:
                from aimud.runtime.replay import replay

                state = replay(save, package, self.store.catalog, self.store.config).state
                self.finish(p, abandon=state.ended is None)
                return
        else:
            if package is None:
                n = self.select("筛选难度", ["全部", "D1", "D2", "D3", "D4"])
                choices = recommendations(
                    list(self.store.packages.values()), p, f"D{n}" if n else ""
                )
                package = choices[
                    self.select(
                        "选择副本 · 按推荐顺序",
                        [f"{v.play.meta.title} · {v.play.meta.difficulty.value}" for v in choices],
                    )
                ]
            seed = secrets.randbelow(SEED_MAX + 1) if self.seed is None else self.seed
            save = self.store.start(
                pid, package.play.meta.id, oracle_seed=seed, saved_at=self.clock()
            )
        log = self.root / "logs" / (sha256(save.run_id.encode()).hexdigest() + ".jsonl")
        result = play_session(
            package,
            self.store.catalog,
            self.store.config,
            load=lambda: self.store.load(pid),
            act=lambda a: self.store.play(pid, a, saved_at=self.clock()),
            log_path=log,
            settlement_key=self.store.key_for(package),
            commit_turn=lambda current, action, ms: self.store.play_turn(
                pid, action, saved_at=self.clock(), active_ms=ms, expected=current
            ),
            input_fn=self.ask,
            output_fn=self.show,
        )
        if result != "quit":
            self.finish(p, abandon=result == "abandon")

    def service(self, p: Profile, cmd: str) -> None:
        w, c = self.store.world, self.store.config
        catalog = self.store.catalog
        pid = p.profile_id
        if cmd == "训练":
            tags = [
                f"{tag.name} · {level} 档 · "
                + (f"{c.TRAIN_COST[level]} 积分" if level < len(c.TRAIN_COST) else "已满级")
                for tag, level in zip(REQUIREMENT_TAGS, p.proficiency, strict=True)
            ]
            tag = REQUIREMENT_TAGS[self.select("训练项目", tags)]
            changed = operations.train(w, pid, tag.id, c)
        elif cmd == "治疗":
            total = 0
            options = []
            for n in range(p.erosion):
                total += min(c.HEAL_CAP, c.HEAL_BASE + c.HEAL_STEP * (p.erosion - n))
                options.append(f"减轻 {n + 1} 点侵蚀 · {total} 积分")
            changed = operations.heal(w, pid, self.select("治疗", options) + 1, c)
        elif cmd == "兑换":
            items = [item for item in catalog.items if item.price is not None]
            i = self.select(
                "兑换后存入仓库",
                [f"{item.name} · {item.price} 积分 · {item.description}" for item in items],
            )
            changed = operations.exchange(
                w, pid, items[i].id, catalog, c, instance_id=secrets.token_hex(16)
            )
        else:
            for i, obj in enumerate(p.inventory, 1):
                mark = "（携带中）" if obj.instance_id in p.carry else ""
                left = "" if obj.uses_left is None else f" · 余 {obj.uses_left} 次"
                self.show(f"{i}. {catalog.lookup(obj.item).name}{left}{mark}")
            ids = list(map(int, self.ask("按槽位输入仓库编号，空格分隔，留空卸下全部 > ").split()))
            if any(i < 1 or i > len(p.inventory) for i in ids):
                raise ValueError("仓库编号无效")
            changed = operations.equip(w, pid, [p.inventory[i - 1].instance_id for i in ids], c)
        self.store.commit(changed)
        self.show("已保存。")

    def _album(self) -> None:
        def rank(row: SettlementSummary) -> tuple[bool, bool]:
            package = self.store.packages.get(row.scenario_id)
            return (
                package is not None and row.package_sha256 == package.sha256,
                row.clear_tier == "perfect",
            )

        # 使用结算历史作唯一数据源，只显示实际抵达的结局，不枚举未解锁分支。
        album: dict[tuple[str, str], SettlementSummary] = {}
        for row in self.store.world.history:
            legacy_guess = row.clear_tier is None and row.reason.startswith(LEGACY_GUESS)
            if row.ending == "ABANDON" or row.clear_tier == "guess" or legacy_guess:
                continue
            key = row.scenario_id, row.ending
            if key not in album or rank(row) > rank(album[key]):
                album[key] = row
        for (sid, eid), row in album.items():
            package = self.store.packages.get(sid)
            ending = (
                next((e for e in package.play.endings if e.id == eid), None)
                if package and package.sha256 == row.package_sha256
                else None
            )
            if package is None or ending is None:
                self.show(f"历史版本 · {row.settled_at} · {sid} · {eid}")
                continue
            label = TIER_NAMES[row.clear_tier] if row.clear_tier else ENDING_NAMES[ending.type]
            self.show(f"《{package.play.meta.title}》 · {label} · {row.settled_at}")
            # 历史中未记下条件变体编号，不能把别的分支正文当成已读内容展示。
            if len(ending.text) == 1:
                self.show(ending.text[0].text)
        if not album:
            self.show("尚未解锁结局。")

    def browse(self, cmd: str) -> None:
        world = self.store.world
        if cmd == "档案":
            for entry in world.codex:
                self.show(f"《{entry.title}》\n{entry.text}")
            if not world.codex:
                self.show("尚未解锁档案。")
        elif cmd == "结局图鉴":
            self._album()
        elif cmd == "历史":
            for record in world.history:
                player = next(p.name for p in world.profiles if p.profile_id == record.profile_id)
                self.show(
                    f"{record.settled_at} · {player} · {record.scenario_id}"
                    f" · {record.ending} · 积分 {record.points_delta:+d}"
                )
            if not world.history:
                self.show("暂无调查记录。")
        else:
            story: Story | None = Story()
            while story:
                title, choices = story.screen(world)
                number = self.select(title, [label for label, _ in choices]) + 1
                story = story.choose(world, number)

    def run(self) -> None:
        while True:
            try:
                if not self.store.world.profiles:
                    self.create()
                p = self.profile()
                erosion = ("清醒", "耳边偶有低语", "倒影已与你错开")[
                    Loadout.from_profile(p).erosion_band
                ]
                commands = ["切换角色", "创建角色", "档案", "历史", "元剧情", "退出"]
                if any(
                    pkg.play.meta.scale == ScaleTier.medium for pkg in self.store.packages.values()
                ):
                    commands.insert(-1, "结局图鉴")
                if p.status == "active":
                    commands = (
                        ["继续调查"]
                        if p.active_run
                        else ["选择副本", "治疗", "训练", "兑换", "整理携带"]
                    ) + commands
                status = "已退场" if p.status == "retired" else erosion
                cmd = commands[
                    self.select(f"主神空间 · {p.name} · {status} · {p.points} 积分", commands)
                ]
                if cmd == "退出":
                    return
                if cmd == "创建角色":
                    self.create()
                elif cmd == "切换角色":
                    profiles = self.store.world.profiles
                    self.current = profiles[
                        self.select("调查员", [q.name for q in profiles])
                    ].profile_id
                elif cmd in ("档案", "历史", "结局图鉴", "元剧情"):
                    self.browse(cmd)
                elif cmd in ("选择副本", "继续调查"):
                    self.play(p)
                else:
                    self.service(p, cmd)
            except (ValueError, ScenarioLoadError) as exc:
                self.show(str(exc))
