"""Pure-logic tests for group-aware blind splits and blind scoring.

Run from the backend directory with: python -I -m pytest tests/test_blind_logic.py
No database or Redis is required.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

from core.errors import DomainError
from domain import blind
from domain.history import INPUTS


def make_row(code, instrument=None, kit=None, *, scale=628, gauge=10.0, alloy=0.5,
             baseline=2.0, tension=300.0, action=3.0, bridge="fixed"):
    return {
        "code": code, "bridge_type": bridge, "scale_mm": scale, "gauge_index": gauge,
        "alloy_index": alloy, "baseline_action": baseline, "tension": tension,
        "action": action, "instrument_code": instrument, "kit_code": kit,
    }


def labels(rows):
    return [(r["instrument_code"], r["kit_code"]) for r in rows]


def test_shared_instrument_merges_rows_into_one_component():
    rows = [
        make_row("R1", "GT-1", "K-1"),
        make_row("R2", "GT-1", "K-2"),
        make_row("R3", "GT-2", "K-3"),
    ]
    components = blind.build_components(rows)
    assert len(components) == 2
    cid_to_rows = {c.cid: {r["code"] for r in c.rows} for c in components}
    assert cid_to_rows["R1"] == {"R1", "R2"}
    assert cid_to_rows["R3"] == {"R3"}


def test_shared_kit_merges_rows_and_transitive_union():
    rows = [
        make_row("R1", "GT-1", "K-1"),
        make_row("R2", "GT-2", "K-1"),       # same kit as R1
        make_row("R3", "GT-2", "K-2"),       # same instrument as R2
        make_row("R4", "GT-3", "K-3"),
    ]
    components = blind.build_components(rows)
    assert len(components) == 2
    big = next(c for c in components if c.cid == "R1")
    assert {r["code"] for r in big.rows} == {"R1", "R2", "R3"}


def test_unlabelled_rows_are_forced_to_fit_side():
    rows = [make_row(f"R{i:02d}", f"GT-{i}", f"K-{i}") for i in range(24)]
    rows.append(make_row("U1"))                       # no labels at all
    rows.append(make_row("U2", instrument="GT-9"))    # half-labelled
    fit, blind_, kits = blind.choose_split(rows)
    assert {r["code"] for r in blind_}.isdisjoint({"U1", "U2"})
    assert {"U1", "U2"} <= {r["code"] for r in fit}
    assert len(blind_) > 0 and len(fit) >= 20


def test_choose_split_prefers_20_percent_and_more_kits():
    # 48 eligible rows in groups of 20/16/12 -> target 9.6; feasible sizes 12,16,20,28...
    rows = []
    n = 0
    for group, (size, kits) in enumerate([
        (20, ("K-A", "K-B")), (16, ("K-C", "K-D")), (12, ("K-E", "K-F", "K-G")),
    ]):
        for i in range(size):
            rows.append(make_row(f"R{n:02d}", f"GT-{group}", kits[i % len(kits)]))
            n += 1
    fit, blind_, kits = blind.choose_split(rows)
    assert len(blind_) == 12                       # |12-9.6| is the smallest gap
    assert len(fit) == 36
    assert kits == 3                               # 12-row group carries three kits
    # No instrument or kit appears on both sides
    fit_guitars = {r["instrument_code"] for r in fit}
    blind_guitars = {r["instrument_code"] for r in blind_}
    fit_kits = {r["kit_code"] for r in fit}
    blind_kits = {r["kit_code"] for r in blind_}
    assert fit_guitars.isdisjoint(blind_guitars)
    assert fit_kits.isdisjoint(blind_kits)


def test_deterministic_tie_break():
    # Two equal-size components, same kit count: the smaller cid must be chosen.
    rows = []
    n = 0
    for cid, guitar in (("AAAA", "GT-A"), ("BBBB", "GT-B")):
        for i in range(10):
            rows.append(make_row(f"{cid}-{i}", guitar, f"K-{cid}-{i}"))
            n += 1
    # Add twenty forced-fit rows to satisfy the fit-corpus minimum.
    for i in range(20):
        rows.append(make_row(f"F{i:02d}"))
    fit, blind_, _ = blind.choose_split(rows)
    assert {r["code"] for r in blind_} == {f"AAAA-{i}" for i in range(10)}


def test_correction_pair_forces_two_groups_together():
    rows = [make_row(f"R{i:02d}", f"GT-{i // 4}", f"K-{i}") for i in range(24)]
    fit_before, blind_before, _ = blind.choose_split(rows)
    components_before = blind.build_components(rows)
    assert len(components_before) == 6
    # A correction links group 0 (rows R00..R03) and group 1 (R04..R07).
    components_after = blind.build_components(rows, [("R00", "R04")])
    assert len(components_after) == 5
    merged = next(c for c in components_after if c.cid == "R00")
    assert {r["code"] for r in merged.rows} == {f"R{i:02d}" for i in range(8)}
    fit_after, blind_after, _ = blind.choose_split(rows, [("R00", "R04")])
    side = {r["code"]: "blind" for r in blind_after} | {r["code"]: "fit" for r in fit_after}
    assert side["R00"] == side["R04"]              # linked records stay on one side


def test_no_labelled_records_is_not_separable():
    rows = [make_row(f"U{i}") for i in range(25)]
    with pytest.raises(DomainError, match="blind split is impossible"):
        blind.choose_split(rows)


def test_small_corpus_cannot_keep_fit_minimum():
    rows = [make_row(f"R{i:02d}", f"GT-{i}", f"K-{i}") for i in range(10)]
    with pytest.raises(DomainError, match="twenty fit rows"):
        blind.choose_split(rows)


def test_empty_corpus_fails():
    with pytest.raises(DomainError, match="No same-bridge"):
        blind.choose_split([])


def test_score_returns_separate_maes_and_rounds():
    fit, blind_rows = _scorable_corpus()
    tension_mae, action_mae = blind.score(fit, blind_rows)
    assert isinstance(tension_mae, float) and tension_mae >= 0
    assert isinstance(action_mae, float) and action_mae >= 0


def test_score_fails_when_blind_point_outside_scope():
    fit, blind_rows = _scorable_corpus()
    blind_rows[0]["scale_mm"] = 750                # never seen in the fit corpus
    with pytest.raises(DomainError, match="outside the range"):
        blind.score(fit, blind_rows)


def test_score_fails_when_fit_corpus_too_small():
    fit, blind_rows = _scorable_corpus()
    with pytest.raises(DomainError, match="Not enough"):
        blind.score(fit[:10], blind_rows)


def test_end_to_end_split_then_score():
    rows = _seed_like_rows(48)
    fit, blind_rows, kit_count = blind.choose_split(rows)
    tension_mae, action_mae = blind.score(fit, blind_rows)
    assert len(fit) == 36 and len(blind_rows) == 12 and kit_count == 3
    assert tension_mae >= 0 and action_mae >= 0


def _scorable_corpus():
    rows = _seed_like_rows(48)
    fit, blind_rows, _ = blind.choose_split(rows)
    return fit, blind_rows


def _seed_like_rows(count):
    """Mimic domain/seed.py: recurring feature values so blind points stay in scope."""
    rows = []
    group_sizes = (20, 16, 12)
    instruments = ("GT-201", "GT-202", "GT-203")
    kit_groups = (("KIT-B1", "KIT-B2"), ("KIT-B3", "KIT-B4"),
                  ("KIT-B5", "KIT-B6", "KIT-B7"))
    index = 0
    for group, (size, instrument, kits) in enumerate(zip(group_sizes, instruments, kit_groups, strict=True)):
        for _ in range(size):
            scale = 608 + (index % 5) * 10
            gauge = 8 + (index % 8) * .5
            alloy = (index % 4) / 3
            baseline = 1.6 + (index % 6) * .1
            tension = 173 + 8 * gauge + 55 * alloy + .25 * (scale - 600)
            action = baseline + .039 * gauge + .22 * alloy + .002 * (scale - 600)
            rows.append(make_row(
                f"BENCH-{index:02d}", instrument, kits[index % len(kits)],
                scale=scale, gauge=gauge, alloy=alloy, baseline=baseline,
                tension=tension, action=action,
            ))
            index += 1
    assert len(rows) == count
    return rows


def test_pls_fit_predict_matches_infer_contract():
    from domain import pls_model
    rows = _seed_like_rows(48)
    fit, blind_rows, _ = blind.choose_split(rows)
    predictions = pls_model.fit_predict(fit, blind_rows[:1])
    assert predictions.shape == (1, 2)
    point = {key: blind_rows[0][key] for key in INPUTS}
    with pytest.raises(DomainError):
        pls_model.fit_predict(fit, [{**point, "scale_mm": 500}])
