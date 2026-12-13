"""固定计划种子、近期去重和边界冲突。"""

from collections import Counter
from random import getstate

import pytest

from aimud.contracts.freeze import canonical_bytes
from aimud.contracts.pipeline import GenSpec, RecentSeedTuple, SeedCard, content_digest
from aimud.seeder import SeedExhaustedError, pools, sample_seed_card


def spec(**kw):
    return GenSpec.model_validate(
        {"scale": "small", "difficulty": "D2", "catalog_version": "v1", "seed": 1, **kw}
    )


def recent(card):
    return RecentSeedTuple(
        genre_shell=card.genre_shell,
        anomaly_nature=card.anomaly_nature,
        emotional_motif=card.emotional_motif,
    )


def test_stable():
    state = getstate()
    request = spec(world_anchors=["雨棚"])
    first = sample_seed_card(request)
    assert first.content.world_anchors == request.world_anchors
    assert first.content_hash == content_digest(first.content)
    assert first.layer == "G0" and first.parents == []
    assert canonical_bytes(first) == canonical_bytes(sample_seed_card(request))
    assert getstate() == state


@pytest.mark.parametrize("restriction", ["recent_tuples", "banned_fingerprints"])
def test_retry(restriction):
    first = sample_seed_card(spec()).content
    request = spec(
        **{restriction: [recent(first) if restriction == "recent_tuples" else first.fingerprint]}
    )
    with pytest.raises(SeedExhaustedError):
        sample_seed_card(request, max_attempts=1)
    second = sample_seed_card(request)
    assert second.content.fingerprint != first.fingerprint
    assert second == sample_seed_card(request)


def test_prefs():
    first = sample_seed_card(spec()).content
    next_card = sample_seed_card(
        spec(
            content_prefs=dict(
                banned_motifs=[first.emotional_motif],
                banned_elements=[first.genre_shell, first.banned_tropes[0]],
            )
        )
    ).content
    assert next_card.emotional_motif != first.emotional_motif
    assert next_card.genre_shell != first.genre_shell
    assert first.banned_tropes[0] not in next_card.banned_tropes
    for excluded in (pools.GENRES, pools.MOTIFS, pools.TROPES, ["雨棚"]):
        with pytest.raises(SeedExhaustedError):
            sample_seed_card(
                spec(content_prefs={"banned_elements": excluded}, world_anchors=["雨棚"])
            )


def test_hundred_planned_seeds():
    cards: list[SeedCard] = []
    for seed in range(100):
        card = sample_seed_card(
            spec(
                seed=seed,
                banned_fingerprints=[c.fingerprint for c in cards],
                recent_tuples=[recent(c) for c in cards[-5:]],
            )
        ).content
        assert recent(card) not in [recent(c) for c in cards[-5:]]
        assert len(set(card.banned_tropes)) == len(card.banned_tropes)
        cards.append(card)
    assert len({c.fingerprint for c in cards}) == 100
    assert set(pools.TROPES) == {t for c in cards for t in c.banned_tropes}
    assert {len(c.banned_tropes) for c in cards} == {2, 3}
    for field, pool in [
        ("genre_shell", pools.GENRES),
        ("anomaly_nature", pools.ANOMALIES),
        ("info_gap_structure", pools.GAPS),
        ("spatial_structure", pools.SPACES),
        ("emotional_motif", pools.MOTIFS),
    ]:
        counts = Counter(getattr(c, field) for c in cards)
        assert set(counts) == set(pool)
        assert min(counts.values()) >= 2 and max(counts.values()) <= 2 * len(cards) / len(pool)
