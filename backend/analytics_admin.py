from datetime import date

from fastapi import APIRouter, Response
from pydantic import BaseModel, Field

from .analytics import csv_export, report
from .auth import A, D

router = APIRouter()


@router.get("/analytics")
async def analytics(
    days: int = 30, start: date | None = None, end: date | None = None, d=D, u=A
):
    return await report(d, days, start, end)


@router.get("/campaigns")
async def campaigns(
    days: int = 30, start: date | None = None, end: date | None = None, d=D, u=A
):
    from .campaigns import report as campaign_report

    return await campaign_report(d, days, start, end)


class Campaign(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    source: str = Field(min_length=1, max_length=60)
    budget_kopecks: int | None = Field(default=None, ge=0, le=10**11, strict=True)


class CampaignStatus(BaseModel):
    id: int = Field(gt=0, le=2**31 - 1)
    enabled: bool


class CampaignSpend(BaseModel):
    id: int = Field(gt=0, le=2**31 - 1)
    day: date
    kopecks: int = Field(ge=0, le=10**11, strict=True)


@router.post("/campaigns")
async def campaign_create(body: Campaign, d=D, u=A):
    from .campaigns import create

    return await create(d, u.id, body.name, body.source, body.budget_kopecks)


@router.post("/campaigns/status")
async def campaign_status(body: CampaignStatus, d=D, u=A):
    from .campaigns import set_status

    return await set_status(d, u.id, body.id, body.enabled)


@router.post("/campaigns/spend")
async def campaign_spend(body: CampaignSpend, d=D, u=A):
    from .campaigns import set_spend

    return await set_spend(d, u.id, body.id, body.day, body.kopecks)


@router.get("/analytics.csv")
async def analytics_csv(
    days: int = 30, start: date | None = None, end: date | None = None, d=D, u=A
):
    data = await report(d, days, start, end)
    filename = f"sbavpn-analytics-{data['from_date']}_{data['to_date']}.csv"
    return Response(
        content=csv_export(data),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
