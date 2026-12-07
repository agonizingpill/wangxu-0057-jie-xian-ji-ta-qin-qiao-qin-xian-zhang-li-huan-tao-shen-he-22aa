"""DB-flow tests for blind scoring and correction withdrawals without a live PostgreSQL.

A small in-memory connection understands the exact statements used by
domain/blind.py so the transaction-level flow (score insert, correction insert,
cross-side withdrawal, MAE nulling) can be exercised end to end.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

from core.errors import DomainError
from domain import blind
from tests.test_blind_logic import _seed_like_rows


class Result:
    def __init__(self, rows):
        self._rows = rows

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return self._rows


class FakeConn:
    def __init__(self, histories):
        self.histories = {row["code"]: dict(row) for row in histories}
        self.scores = {}
        self.corrections = []
        self._next_score = 0
        self._next_correction = 0

    def execute(self, sql, params=None):
        params = params or ()
        compact = " ".join(sql.split())
        if compact.startswith("SELECT pg_advisory_xact_lock"):
            return Result([])
        if compact.startswith("SELECT * FROM bench_histories WHERE bridge_type="):
            rows = [r for r in self.histories.values() if r["bridge_type"] == params[0]]
            return Result(sorted(rows, key=lambda r: r["code"]))
        if compact.startswith("SELECT * FROM bench_histories WHERE code="):
            row = self.histories.get(params[0])
            if row is None or row["bridge_type"] != params[1]:
                return Result([])
            return Result([row])
        if compact.startswith("SELECT original_code,revised_code FROM bench_corrections"):
            return Result([
                {"original_code": c["original_code"], "revised_code": c["revised_code"]}
                for c in self.corrections if c["bridge_type"] == params[0]
            ])
        if compact.startswith("INSERT INTO blind_scores"):
            (bridge, fit_codes, blind_codes, blind_count, fit_count, kit_count,
             tension_mae, action_mae) = params
            self._next_score += 1
            row = {
                "id": self._next_score, "bridge_type": bridge, "fit_codes": list(fit_codes),
                "blind_codes": list(blind_codes), "blind_count": blind_count,
                "fit_count": fit_count, "distinct_kit_count": kit_count,
                "tension_mae": tension_mae, "action_mae": action_mae,
                "status": "active", "withdrawn_at": None,
            }
            self.scores[row["id"]] = row
            return Result([dict(row)])
        if compact.startswith("INSERT INTO bench_corrections"):
            original, revised, bridge, actor = params
            self._next_correction += 1
            row = {
                "id": self._next_correction, "original_code": original,
                "revised_code": revised, "bridge_type": bridge, "by_admin": actor,
            }
            self.corrections.append(row)
            return Result([dict(row)])
        if "FROM blind_scores WHERE bridge_type=" in compact and "status='active'" in compact:
            rows = [dict(s) for s in self.scores.values()
                    if s["bridge_type"] == params[0] and s["status"] == "active"]
            return Result(sorted(rows, key=lambda r: r["id"]))
        if compact.startswith("SELECT * FROM blind_scores ORDER BY id DESC"):
            rows = [dict(s) for s in self.scores.values()]
            return Result(sorted(rows, key=lambda r: r["id"], reverse=True))
        if compact.startswith("SELECT * FROM blind_scores WHERE bridge_type=%s ORDER BY id DESC"):
            rows = [dict(s) for s in self.scores.values() if s["bridge_type"] == params[0]]
            return Result(sorted(rows, key=lambda r: r["id"], reverse=True))
        if compact.startswith("UPDATE blind_scores SET status='withdrawn'"):
            score = self.scores[params[0]]
            score.update(status="withdrawn", tension_mae=None, action_mae=None,
                         withdrawn_at="now")
            return Result([])
        if compact.startswith("SELECT * FROM blind_scores WHERE id="):
            row = self.scores.get(params[0])
            return Result([dict(row)] if row else [])
        raise AssertionError(f"unexpected SQL: {compact}")


@pytest.fixture()
def conn():
    return FakeConn(_seed_like_rows(48))


def test_validation_persists_split_and_both_maes(conn):
    score = blind.run_validation(conn, "fixed")
    assert score["status"] == "active"
    assert score["blind_count"] == 12 and score["fit_count"] == 36
    assert score["distinct_kit_count"] == 3
    assert isinstance(score["tension_mae"], float)
    assert isinstance(score["action_mae"], float)
    # The two partitions are disjoint and cover the corpus.
    assert not set(score["fit_codes"]) & set(score["blind_codes"])
    assert len(score["fit_codes"]) + len(score["blind_codes"]) == 48


def test_correction_across_sides_withdraws_score_and_nulls_maes(conn):
    score = blind.run_validation(conn, "fixed")
    fit_code = score["fit_codes"][0]
    blind_code = score["blind_codes"][0]
    outcome = blind.record_correction(
        conn, "fixed", blind.Correction(original_code=fit_code, revised_code=blind_code), "admin"
    )
    assert outcome["withdrawn_scores"] == [score["id"]]
    updated = blind.get_score(conn, score["id"])
    assert updated["status"] == "withdrawn"
    assert updated["tension_mae"] is None and updated["action_mae"] is None
    assert updated["withdrawn_at"] is not None


def test_correction_on_one_side_keeps_score_active(conn):
    score = blind.run_validation(conn, "fixed")
    fit_codes = score["fit_codes"]
    outcome = blind.record_correction(
        conn, "fixed", blind.Correction(original_code=fit_codes[0], revised_code=fit_codes[1]), "admin"
    )
    assert outcome["withdrawn_scores"] == []
    assert blind.get_score(conn, score["id"])["status"] == "active"


def test_correction_rejects_unknown_record(conn):
    with pytest.raises(DomainError, match="not found"):
        blind.record_correction(
            conn, "fixed", blind.Correction(original_code="BENCH-00", revised_code="NOPE-9"), "admin"
        )


def test_correction_rejects_record_from_other_bridge(conn):
    row = conn.histories["BENCH-00"]
    row["bridge_type"] = "floating"
    with pytest.raises(DomainError, match="not found"):
        blind.record_correction(
            conn, "fixed", blind.Correction(original_code="BENCH-00", revised_code="BENCH-01"), "admin"
        )


def test_two_scores_only_the_cross_linked_one_is_withdrawn(conn):
    first = blind.run_validation(conn, "fixed")
    second = blind.run_validation(conn, "fixed")
    # Both scores share the same deterministic split; link a fit to a blind code.
    fit_code, blind_code = first["fit_codes"][0], first["blind_codes"][0]
    outcome = blind.record_correction(
        conn, "fixed", blind.Correction(original_code=fit_code, revised_code=blind_code), "admin"
    )
    assert outcome["withdrawn_scores"] == [first["id"], second["id"]]


def test_score_is_cross_linked_helper():
    score_row = {"fit_codes": ["A", "B"], "blind_codes": ["C", "D"]}
    assert blind.score_is_cross_linked(score_row, [("A", "C")])
    assert blind.score_is_cross_linked(score_row, [("D", "B")])
    assert not blind.score_is_cross_linked(score_row, [("A", "B")])
    assert not blind.score_is_cross_linked(score_row, [("C", "D")])
    assert not blind.score_is_cross_linked(score_row, [("X", "Y")])
