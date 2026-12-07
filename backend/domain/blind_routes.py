"""Blind validation scores and late bench-record corrections."""
from fastapi import APIRouter, Depends, Query

from core.access import allow
from core.db import transaction
from domain import blind
from domain.bridge_book import Bridge

router = APIRouter(tags=["Blind validation"])

# Stable advisory-lock keys, one per bridge class.
LOCK_KEY = {"fixed": 884310, "floating": 884311}


def _lock(conn, bridge):
    conn.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK_KEY[bridge],))


@router.post("/blind-scores", status_code=201)
def score(bridge: Bridge = Query(...), actor=Depends(allow("operator", "admin"))):
    with transaction() as conn:
        _lock(conn, bridge)
        return blind.run_validation(conn, bridge)


@router.get("/blind-scores")
def scores(bridge: Bridge | None = Query(default=None), _actor=Depends(allow())):
    with transaction() as conn:
        return blind.list_scores(conn, bridge)


@router.get("/blind-scores/{ident}")
def detail(ident: int, _actor=Depends(allow())):
    with transaction() as conn:
        return blind.get_score(conn, ident)


@router.post("/bench-corrections", status_code=201)
def correct(body: blind.Correction, bridge: Bridge = Query(...), actor=Depends(allow("admin"))):
    with transaction() as conn:
        _lock(conn, bridge)
        return blind.record_correction(conn, bridge, body, actor["username"])
