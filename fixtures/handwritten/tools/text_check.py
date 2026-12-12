"""Approximate read-only text gate for a Scenario JSON (until the official M12a exists).

One layered BFS over all reachable states (public APIs only) computes, per
(slot, variant), where it is shown and the knowledge guaranteed there
(C0 11.4 table), then flags spoilers, dead variants, placeholders.
Always exits 0 (it is a report).
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

from aimud.contracts.scenario import Action, Scenario, is_display
from aimud.contracts.state import LogicalKey, State, build_index, logical_key
from aimud.contracts.text import TextVariant, text_slot_id
from aimud.interpreter import active_overlays, initial_state, menu, select_variant, successors

# term -> knowledge id that must be guaranteed where the term appears;
# None = only report as info (with locations).
EXTRA_TERMS: dict[str, str | None] = {
    "三十六": "KN_tally",
    "三十九": "KN_drowned",
    "附册": "KN_appendix",
    "现存": None,
}
# slot glob patterns allowed to contain a given extra term (reported, not flagged).
EXTRA_TERM_EXCEPTIONS: dict[str, list[str]] = {
    "现存": ["AC_bellpit__cp_*"],
}
PLACEHOLDER = "【占位】"
ALL = -1  # identity for bitmask AND


class Slot:
    __slots__ = ("category", "default", "owner", "slot", "texts")

    def __init__(
        self, slot: str, category: str, owner: str, variants: list[TextVariant] | tuple[str, ...]
    ) -> None:
        self.slot = slot
        self.category = category
        self.owner = owner
        self.texts = tuple(v if isinstance(v, str) else v.text for v in variants)
        self.default = len(self.texts) - 1


def build_slots(sc: Scenario) -> dict[str, Slot]:
    t: dict[str, Slot] = {}
    for scene in sc.scenes:
        s = text_slot_id("first_visit", scene.id)
        t[s] = Slot(s, "scene", scene.id, scene.text.first_visit)
        s = text_slot_id("revisit", scene.id)
        t[s] = Slot(s, "scene", scene.id, scene.text.revisit)
        for a in scene.actions:
            s = text_slot_id("label", a.id)
            t[s] = Slot(s, "label", a.id, a.label)
            for o, b in a.outcomes:
                s = text_slot_id("outcome", a.id, o)
                t[s] = Slot(s, "outcome", a.id, b.text)
    for e in sc.events:
        s = text_slot_id("event", e.id)
        t[s] = Slot(s, "event", e.id, e.text)
    for ed in sc.endings:
        s = text_slot_id("ending", ed.id)
        t[s] = Slot(s, "ending", ed.id, ed.text)
    for ov in sc.overlays:
        s = text_slot_id("overlay", ov.id)
        t[s] = Slot(s, "overlay", ov.id, (ov.text,))
    return t


class Usage:
    """key (slot, variant) -> [count, AND(knowledge), AND(delta)=0]; outcome/event use after."""

    def __init__(self) -> None:
        self.d: dict[tuple[str, int], list[int]] = {}

    def add(self, slot: str, vi: int, before: int, after: int | None = None) -> None:
        # C0 ec28caa: outcome / event texts use AND(knowledge after effects).
        if after is not None:
            before, after = after, None
        r = self.d.get((slot, vi))
        delta = 0 if after is None else after & ~before
        if r is None:
            self.d[(slot, vi)] = [1, before, delta if after is not None else 0]
            return
        r[0] += 1
        r[1] &= before
        if after is not None:
            r[2] &= delta
        # for plain (after None) entries delta is kept 0 (min = before | 0)


def bfs(sc: Scenario, cap: int, progress_every: int) -> dict[str, Any]:
    idx = build_index(sc)
    actions: dict[str, Action] = {a.id: a for s_ in sc.scenes for a in s_.actions}
    scenes = {s_.id: s_ for s_ in sc.scenes}
    endings = {e.id: e for e in sc.endings}
    s0 = initial_state(sc, idx)
    layers: dict[int, dict[LogicalKey, State]] = {s0.step: {logical_key(s0): s0}}
    use = Usage()
    entered_scenes: set[str] = set()
    total = 1
    edges = 0
    mismatch = 0
    capped = False
    nxt = progress_every
    t0 = time.perf_counter()

    # s0: start scene first_visit
    start = scenes[s0.scene]
    use.add(
        text_slot_id("first_visit", start.id),
        select_variant(sc, idx, s0, start.text.first_visit),
        s0.knowledge,
    )

    while layers and not capped:
        layer = layers.pop(min(layers))
        for s in layer.values():
            if s.ended is not None:
                ed = endings[s.ended]
                use.add(
                    text_slot_id("ending", ed.id),
                    select_variant(sc, idx, s, ed.text),
                    s.knowledge,
                )
                continue
            kb = s.knowledge
            for ov in active_overlays(sc, idx, s):
                use.add(text_slot_id("overlay", ov), 0, kb)
            items = menu(sc, idx, s)
            for item in items:
                act = actions[item.action]
                vi = 0 if len(act.label) == 1 else select_variant(sc, idx, s, act.label)
                use.add(text_slot_id("label", act.id), vi, kb)
            for item in items:
                if not item.enabled:
                    continue
                act = actions[item.action]
                if is_display(act):
                    continue
                for br in successors(sc, idx, s, item.action):
                    if br.fault is not None or br.result is None:
                        continue
                    edges += 1
                    ns = br.result.state
                    log = br.result.log
                    rend = log.rendered
                    if rend:
                        r0 = rend[0]
                        use.add(
                            r0.slot,
                            r0.variant_index,
                            log.knowledge_before_action,
                            log.knowledge_after_action,
                        )
                        evs = rend[1:]
                        if len(evs) == len(log.event_knowledge_before):
                            for r, eb, ea in zip(
                                evs,
                                log.event_knowledge_before,
                                log.event_knowledge_after,
                                strict=True,
                            ):
                                use.add(r.slot, r.variant_index, eb, ea)
                        else:
                            mismatch += 1
                    if log.entered_new_scene:
                        entered_scenes.add(log.scene_after)
                        if ns.ended is None:
                            sc_ = scenes[ns.scene]
                            for kind, vl in (
                                ("first_visit", sc_.text.first_visit),
                                ("revisit", sc_.text.revisit),
                            ):
                                use.add(
                                    text_slot_id(kind, sc_.id),
                                    select_variant(sc, idx, ns, vl),
                                    ns.knowledge,
                                )
                    tgt = layers.setdefault(ns.step, {})
                    k = logical_key(ns)
                    if k not in tgt:
                        tgt[k] = ns
                        total += 1
            if total > cap:
                capped = True
                break
            if progress_every and total >= nxt:
                print(
                    f"[progress] states={total} edges={edges} t={time.perf_counter() - t0:.1f}s",
                    file=sys.stderr,
                    flush=True,
                )
                nxt = total + progress_every
    return {
        "idx": idx,
        "use": use,
        "entered_scenes": entered_scenes,
        "states": total,
        "edges": edges,
        "capped": capped,
        "event_mismatch": mismatch,
        "elapsed": time.perf_counter() - t0,
    }


def mask_names(mask: int, ids: tuple[str, ...]) -> list[str]:
    return [k for i, k in enumerate(ids) if (mask >> i) & 1]


def analyse(sc: Scenario, res: dict[str, Any]) -> dict[str, Any]:
    idx = res["idx"]
    use: Usage = res["use"]
    slots = build_slots(sc)
    kids = idx.knowledge_ids
    kpos = {k: i for i, k in enumerate(kids)}
    full = (1 << len(kids)) - 1

    fact_mask: dict[str, int] = defaultdict(int)
    for kd in sc.qualities.knowledge:
        for f in kd.fact_refs:
            fact_mask[f] |= 1 << kpos[kd.id]
    terms = [(f.id, t) for f in sc.truth.facts for t in f.spoiler_terms if t]

    spoilers: list[dict[str, Any]] = []
    extra_flags: list[dict[str, Any]] = []
    extra_info: list[dict[str, Any]] = []
    placeholders: list[dict[str, Any]] = []
    dead: list[dict[str, Any]] = []
    usage_rows: list[dict[str, Any]] = []

    for (slot, vi), (cnt, ab, ad) in sorted(use.d.items()):
        mk = (ab | ad) & full
        usage_rows.append(
            {"slot": slot, "variant": vi, "count": cnt, "min_knowledge": mask_names(mk, kids)}
        )

    mk_int = {key: (v[1] | v[2]) & full for key, v in use.d.items()}

    for sl in slots.values():
        for vi, text in enumerate(sl.texts):
            key = (sl.slot, vi)
            occ = key in use.d
            if PLACEHOLDER in text:
                placeholders.append({"slot": sl.slot, "variant": vi, "occurs": occ})
            if not occ:
                continue
            m = mk_int[key]
            for fid, term in terms:
                fm = fact_mask.get(fid, 0)
                # C0 ec28caa: unreferenced facts' terms are allowed only in ending texts.
                if fm == 0 and sl.category == "ending":
                    continue
                if term in text and not (m & fm):
                    spoilers.append(
                        {
                            "slot": sl.slot,
                            "variant": vi,
                            "term": term,
                            "fact": fid,
                            "min_knowledge": mask_names(m, kids),
                        }
                    )
            for term, kn in EXTRA_TERMS.items():
                if term not in text:
                    continue
                exc = any(fnmatch.fnmatch(sl.slot, p) for p in EXTRA_TERM_EXCEPTIONS.get(term, []))
                rec = {
                    "slot": sl.slot,
                    "variant": vi,
                    "term": term,
                    "required": kn,
                    "min_knowledge": mask_names(m, kids),
                }
                if kn is None or exc:
                    rec["note"] = "exception" if exc else "info"
                    extra_info.append(rec)
                elif not (m >> kpos[kn]) & 1:
                    extra_flags.append(rec)
        # dead variants (non-default)
        for vi in range(sl.default):
            if (sl.slot, vi) in use.d:
                continue
            if sl.slot.endswith("/revisit") and sl.owner not in res["entered_scenes"]:
                continue
            dead.append({"slot": sl.slot, "variant": vi, "category": sl.category})

    stats: dict[str, dict[str, int]] = {}
    for sl in slots.values():
        cat = sl.category
        if cat == "scene":
            cat = "scene"
        st = stats.setdefault(cat, {"slots": 0, "variants": 0, "chars": 0})
        st["slots"] += 1
        st["variants"] += len(sl.texts)
        st["chars"] += sum(len("".join(t.split())) for t in sl.texts)
    return {
        "spoilers": spoilers,
        "extra_term_violations": extra_flags,
        "extra_term_info": extra_info,
        "dead_variants": dead,
        "placeholders": placeholders,
        "stats": stats,
        "usage": usage_rows,
    }


def print_report(path: str, res: dict[str, Any], rep: dict[str, Any]) -> None:
    print(f"== text_check: {path}")
    print(
        f"states={res['states']} edges={res['edges']} elapsed={res['elapsed']:.1f}s"
        + ("  CAPPED" if res["capped"] else "")
        + (f"  event_ref_mismatch={res['event_mismatch']}" if res["event_mismatch"] else "")
    )
    print("-- stats (all variants; chars exclude whitespace)")
    tot = 0
    for cat, st in sorted(rep["stats"].items()):
        tot += st["chars"]
        print(f"  {cat:8s} slots={st['slots']:4d} variants={st['variants']:4d} chars={st['chars']}")
    print(f"  total chars={tot}")
    print(f"-- SPOILER ({len(rep['spoilers'])})")
    for r in rep["spoilers"]:
        print(
            f"  {r['slot']}#{r['variant']} term={r['term']!r} fact={r['fact']} "
            f"min_k={r['min_knowledge']}"
        )
    print(f"-- EXTRA_TERMS violations ({len(rep['extra_term_violations'])})")
    for r in rep["extra_term_violations"]:
        print(
            f"  {r['slot']}#{r['variant']} term={r['term']!r} needs {r['required']} "
            f"min_k={r['min_knowledge']}"
        )
    print(f"-- EXTRA_TERMS info ({len(rep['extra_term_info'])})")
    for r in rep["extra_term_info"]:
        print(f"  [{r['note']}] {r['slot']}#{r['variant']} term={r['term']!r}")
    print(f"-- DEAD VARIANT ({len(rep['dead_variants'])})")
    for r in rep["dead_variants"]:
        print(f"  {r['slot']}#{r['variant']}")
    ph = rep["placeholders"]
    print(f"-- PLACEHOLDER ({len(ph)})")
    for r in ph[:40]:
        print(f"  {r['slot']}#{r['variant']}" + ("" if r["occurs"] else " (never shown)"))
    if len(ph) > 40:
        print(f"  ... {len(ph) - 40} more (see --json)")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("path", nargs="?", default="fixtures/handwritten/scenario.json")
    ap.add_argument("--json", dest="json_out", default=None)
    ap.add_argument("--cap", type=int, default=3_000_000)
    ap.add_argument("--progress-every", type=int, default=100_000)
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    sc = Scenario.model_validate_json(Path(args.path).read_text(encoding="utf-8"))
    res = bfs(sc, args.cap, args.progress_every)
    if res["capped"]:
        print(f"ABORT: state cap {args.cap} exceeded; results incomplete", file=sys.stderr)
    rep = analyse(sc, res)
    print_report(args.path, res, rep)
    if args.json_out:
        out = {k: v for k, v in res.items() if k in ("states", "edges", "capped", "elapsed")}
        out.update(rep)
        Path(args.json_out).write_text(
            json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
