"""Group-aware blind validation of the bench tension/action estimates.

Records carrying both an instrument code and a kit code are the blind-test
candidates. Records that share an instrument or a kit (or a late correction
link) are unioned into one component so the two sides of a validation can
never split the same guitar or the same string batch. Records missing either
label are always kept on the fit side.

The split first seeks a blind partition whose size is closest to one fifth of
the bridge corpus, then maximises the number of distinct blind string batches,
and finally breaks ties deterministically on component ids.
"""
from dataclasses import dataclass

import numpy as np
from pydantic import BaseModel, Field

from core.errors import DomainError
from domain import pls_model
from domain.bridge_book import Bridge, Code
from domain.history import OUTPUTS

BLIND_RATIO = 0.2
MIN_FIT_ROWS = 20


class Correction(BaseModel):
    original_code: str = Field(pattern=Code)
    revised_code: str = Field(pattern=Code)


@dataclass(frozen=True)
class Component:
    cid: str
    rows: tuple
    size: int
    kits: frozenset


def build_components(rows, correction_pairs=()):
    """Union labelled rows by shared instrument/kit and by correction links."""
    parent = list(range(len(rows)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    by_instrument, by_kit, by_code = {}, {}, {}
    for i, row in enumerate(rows):
        by_code[row["code"]] = i
        instrument, kit = row.get("instrument_code"), row.get("kit_code")
        if instrument is None or kit is None:
            continue
        if instrument in by_instrument:
            union(i, by_instrument[instrument])
        else:
            by_instrument[instrument] = i
        if kit in by_kit:
            union(i, by_kit[kit])
        else:
            by_kit[kit] = i
    for original, revised in correction_pairs:
        if original in by_code and revised in by_code:
            union(by_code[original], by_code[revised])

    groups = {}
    for i, row in enumerate(rows):
        groups.setdefault(find(i), []).append(row)
    components = []
    for members in groups.values():
        labelled = [r for r in members if r.get("instrument_code") and r.get("kit_code")]
        if not labelled:
            continue
        members.sort(key=lambda r: r["code"])
        cid = members[0]["code"]
        components.append(Component(
            cid=cid,
            rows=tuple(members),
            size=len(members),
            kits=frozenset(r["kit_code"] for r in labelled),
        ))
    components.sort(key=lambda c: c.cid)
    return components


def _better(candidate, current):
    """Closer to the target blind size first, then more kits, then smaller ids."""
    if current is None or candidate[0] != current[0]:
        return current is None or candidate[0] < current[0]
    if candidate[1] != current[1]:
        return candidate[1] > current[1]
    return candidate[2] < current[2]


def choose_split(rows, correction_pairs=()):
    """Return (fit_rows, blind_rows, distinct_kit_count) for one bridge class."""
    total = len(rows)
    if total == 0:
        raise DomainError(409, "No same-bridge workbench measurements to validate")
    forced_fit = [r for r in rows if not r.get("instrument_code") or not r.get("kit_code")]
    components = build_components(rows, correction_pairs)
    eligible = sum(c.size for c in components)
    if eligible == 0:
        raise DomainError(409, "No records carry both an instrument and a kit code, so a blind split is impossible")
    target = BLIND_RATIO * total
    cap = max(0, total - MIN_FIT_ROWS)
    if cap == 0:
        raise DomainError(409, "Keeping at least twenty fit rows leaves no room for a blind set")

    # State: blind_size -> (distance, distinct_kits, sorted component ids)
    states = {0: (0.0, 0, ())}
    for component in components:
        for size, state in list(states.items()):
            nxt = size + component.size
            if nxt > cap:
                continue
            candidate = (
                abs(nxt - target),
                state[1] + len(component.kits),
                tuple(sorted(state[2] + (component.cid,))),
            )
            if _better(candidate, states.get(nxt)):
                states[nxt] = candidate
    choices = [s for s in states if s > 0]
    if not choices:
        raise DomainError(409, "Every connected group is too large; the corpus cannot be split without leakage")
    best_size = min(choices, key=lambda s: (states[s][0], -states[s][1], states[s][2]))
    chosen = set(states[best_size][2])

    blind_rows, fit_rows = [], list(forced_fit)
    for component in components:
        (blind_rows if component.cid in chosen else fit_rows).extend(component.rows)
    blind_rows.sort(key=lambda r: r["code"])
    fit_rows.sort(key=lambda r: r["code"])
    if len(fit_rows) < MIN_FIT_ROWS or not blind_rows:
        raise DomainError(409, "No leakage-free blind split can keep both a twenty-row fit corpus and a blind set")
    return fit_rows, blind_rows, states[best_size][1]


def score(fit_rows, blind_rows):
    """Fit on the fit side and return separate mean absolute errors."""
    predictions = pls_model.fit_predict(
        fit_rows, blind_rows,
        scope_message="Blind record falls outside the range covered by the fit corpus",
    )
    actual = np.array([[row[key] for key in OUTPUTS] for row in blind_rows], dtype=float)
    errors = np.abs(predictions - actual)
    return round(float(errors[:, 0].mean()), 6), round(float(errors[:, 1].mean()), 6)


def run_validation(conn, bridge: Bridge):
    rows = _bench_rows(conn, bridge)
    corrections = conn.execute(
        "SELECT original_code,revised_code FROM bench_corrections WHERE bridge_type=%s", (bridge,)
    ).fetchall()
    pairs = [(c["original_code"], c["revised_code"]) for c in corrections]
    fit_rows, blind_rows, kit_count = choose_split(rows, pairs)
    tension_mae, action_mae = score(fit_rows, blind_rows)
    saved = conn.execute(
        "INSERT INTO blind_scores(bridge_type,fit_codes,blind_codes,blind_count,fit_count,"
        "distinct_kit_count,tension_mae,action_mae) VALUES(%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
        (bridge, [r["code"] for r in fit_rows], [r["code"] for r in blind_rows],
         len(blind_rows), len(fit_rows), kit_count, tension_mae, action_mae),
    ).fetchone()
    return saved


def record_correction(conn, bridge: Bridge, body: Correction, actor: str):
    original = _bench_row(conn, body.original_code, bridge)
    revised = _bench_row(conn, body.revised_code, bridge)
    conn.execute(
        "INSERT INTO bench_corrections(original_code,revised_code,bridge_type,by_admin) "
        "VALUES(%s,%s,%s,%s) RETURNING *",
        (original["code"], revised["code"], bridge, actor),
    ).fetchone()
    withdrawn = _withdraw_connected_scores(conn, bridge)
    return {
        "original_code": original["code"],
        "revised_code": revised["code"],
        "bridge_type": bridge,
        "withdrawn_scores": withdrawn,
    }


def _withdraw_connected_scores(conn, bridge):
    """Withdraw active scores whose fit and blind sides the correction now joins."""
    corrections = conn.execute(
        "SELECT original_code,revised_code FROM bench_corrections WHERE bridge_type=%s", (bridge,)
    ).fetchall()
    active = conn.execute(
        "SELECT * FROM blind_scores WHERE bridge_type=%s AND status='active' ORDER BY id", (bridge,)
    ).fetchall()
    pairs = [(c["original_code"], c["revised_code"]) for c in corrections]
    withdrawn = []
    for item in active:
        if score_is_cross_linked(item, pairs):
            conn.execute(
                "UPDATE blind_scores SET status='withdrawn',withdrawn_at=now(),"
                "tension_mae=NULL,action_mae=NULL WHERE id=%s",
                (item["id"],),
            )
            withdrawn.append(item["id"])
    return withdrawn


def score_is_cross_linked(score_row, correction_pairs):
    """True when a correction joins a record on the fit side to one on the blind side."""
    fit_side = set(score_row["fit_codes"])
    blind_side = set(score_row["blind_codes"])
    return any(
        (a in fit_side and b in blind_side) or (b in fit_side and a in blind_side)
        for a, b in correction_pairs
    )


def _bench_rows(conn, bridge):
    return conn.execute(
        "SELECT * FROM bench_histories WHERE bridge_type=%s ORDER BY code", (bridge,)
    ).fetchall()


def _bench_row(conn, code, bridge):
    row = conn.execute(
        "SELECT * FROM bench_histories WHERE code=%s AND bridge_type=%s", (code, bridge)
    ).fetchone()
    if row is None:
        raise DomainError(404, "Bench history record not found for this bridge type")
    return row


def list_scores(conn, bridge: Bridge | None):
    if bridge is None:
        return conn.execute("SELECT * FROM blind_scores ORDER BY id DESC").fetchall()
    return conn.execute(
        "SELECT * FROM blind_scores WHERE bridge_type=%s ORDER BY id DESC", (bridge,)
    ).fetchall()


def get_score(conn, ident: int):
    row = conn.execute("SELECT * FROM blind_scores WHERE id=%s", (ident,)).fetchone()
    if row is None:
        raise DomainError(404, "Blind validation score not found")
    return row
