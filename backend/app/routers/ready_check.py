"""POST /api/ready-check — household readiness check for natural hazards."""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .. import ready_check as rc

router = APIRouter(tags=["ready check"])

NO_STORE = {"Cache-Control": "no-store"}


class Household(BaseModel):
    kids: bool = False
    pets: bool = False
    mobilityHelp: bool = False
    noCar: bool = False


class ReadyCheckQuery(BaseModel):
    lat: float = Field(ge=-90, le=90, allow_inf_nan=False)
    lng: float = Field(ge=-180, le=180, allow_inf_nan=False)
    household: Household = Field(default_factory=Household)


@router.post("/ready-check")
def ready_check(body: ReadyCheckQuery) -> JSONResponse:
    """Household readiness check.

    Returns the relative hazard exposure for the given location, go-to safe
    areas and places for each hazard that is moderate or high (or the top two
    when all are low), plus household-specific notes and any active outlook
    items near the point.

    Also returns a written preparedness plan (``plan``), the writer used
    (``method``: ``"model"`` | ``"template"`` | ``"template-fallback"``),
    how many LLM attempts were made (``attempts``), the number-checker result
    (``check``), and a structured JSON checklist (``checklist``).

    Location is in the request body so coordinates never appear in URLs or
    access logs.
    """
    result = rc.run(body.lat, body.lng, body.household.model_dump())
    return JSONResponse(result, headers=NO_STORE)
