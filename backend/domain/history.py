"""Measured bench histories for a known bridge class."""
from pydantic import BaseModel, Field, model_validator

from core.errors import DomainError
from domain.bridge_book import Bridge, Code

INPUTS=("scale_mm","gauge_index","alloy_index","baseline_action")
OUTPUTS=("tension","action")


class Sample(BaseModel):
    code: str = Field(pattern=Code)
    bridge_type: Bridge
    scale_mm: int = Field(ge=500,le=750)
    gauge_index: float = Field(ge=5,le=25,allow_inf_nan=False)
    alloy_index: float = Field(ge=0,le=1,allow_inf_nan=False)
    baseline_action: float = Field(ge=.5,le=6,allow_inf_nan=False)
    tension: float = Field(gt=0,le=1200,allow_inf_nan=False)
    action: float = Field(gt=0,le=10,allow_inf_nan=False)
    instrument_code: str | None = Field(default=None,pattern=Code)
    kit_code: str | None = Field(default=None,pattern=Code)

    @model_validator(mode="after")
    def labels_come_together(self):
        if (self.instrument_code is None)!=(self.kit_code is None):
            raise DomainError(422,"Bench records need both an instrument code and a kit code, or neither")
        return self


def add(conn,item):
    return conn.execute(
        "INSERT INTO bench_histories(code,bridge_type,scale_mm,gauge_index,alloy_index,baseline_action,"
        "tension,action,instrument_code,kit_code) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
        [item.code,item.bridge_type,*[getattr(item,k) for k in (*INPUTS,*OUTPUTS)],
         item.instrument_code,item.kit_code],
    ).fetchone()


def load(conn,bridge):
    return conn.execute(
        "SELECT * FROM bench_histories WHERE bridge_type=%s ORDER BY code",(bridge,)
    ).fetchall()
