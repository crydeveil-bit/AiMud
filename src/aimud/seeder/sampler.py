"""G0 的确定性抽样与近期去重。"""

from random import Random

from aimud.contracts.pipeline import GenSpec, LayerEnvelope, SeedCard, content_digest
from aimud.seeder import pools


class SeedExhaustedError(ValueError):
    """边界过滤后没有足够候选，或在尝试上限内无法避开历史组合。"""


# 纯函数使用固定逻辑时刻，真实编译时间由 M10 写进 Provenance。
LOGICAL_EPOCH = "1970-01-01T00:00:00Z"


def sample_seed_card(spec: GenSpec, *, max_attempts: int = 64) -> LayerEnvelope[SeedCard]:
    rng = Random(spec.seed)
    banned = (*spec.content_prefs.banned_elements, *spec.content_prefs.banned_motifs)

    def allowed(value: str) -> bool:
        return not any(term and term in value for term in banned)

    if not all(
        allowed(v) for v in [*spec.world_anchors, spec.archetype, spec.scale, spec.difficulty]
    ):
        raise SeedExhaustedError("固定规格与内容边界冲突")
    axes = [
        tuple(filter(allowed, pool))
        for pool in (pools.GENRES, pools.ANOMALIES, pools.GAPS, pools.SPACES, pools.MOTIFS)
    ]
    tropes = tuple(filter(allowed, pools.TROPES))
    if not all(axes) or len(tropes) < 2:
        raise SeedExhaustedError("禁用项过滤后候选不足")
    recent = {(t.genre_shell, t.anomaly_nature, t.emotional_motif) for t in spec.recent_tuples}
    excluded = set(spec.banned_fingerprints)
    for _ in range(max_attempts):
        genre, anomaly, gap, space, motif = (rng.choice(pool) for pool in axes)
        if (genre, anomaly, motif) in recent:
            continue
        # 更换排除的套路、世界锚点或难度不能把同一核心结构变为新剧本。
        fingerprint = content_digest(
            [spec.archetype, spec.scale, genre, anomaly, gap, space, motif]
        )
        if fingerprint in excluded:
            continue
        card = SeedCard.model_validate(
            dict(
                genre_shell=genre,
                anomaly_nature=anomaly,
                info_gap_structure=gap,
                spatial_structure=space,
                emotional_motif=motif,
                difficulty=spec.difficulty,
                world_anchors=spec.world_anchors,
                banned_tropes=rng.sample(tropes, rng.randint(2, min(3, len(tropes)))),
                fingerprint=fingerprint,
            )
        )
        return LayerEnvelope[SeedCard](
            layer="G0",
            content=card,
            content_hash=content_digest(card),
            parents=[],
            created_at=LOGICAL_EPOCH,
        )
    raise SeedExhaustedError(f"{max_attempts} 次内未找到新组合")
