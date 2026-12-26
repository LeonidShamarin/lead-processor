"""Public demo: the same analysis, but nothing is written anywhere.

`main.py` sends a lead to Airtable and Telegram. On a public page that would let any visitor
write to the owner's table and chat, so the demo only shows what would be sent.
"""

import os
import time
from collections import OrderedDict, deque
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, ValidationError

from ai_service import _build_chain, _fallback_analysis, analyze_lead
from models import LeadRequest, ProcessedLead
from telegram import _format_message

PAGE = Path(__file__).resolve().parent / "web" / "demo.html"


class RunLimiter:
    """Model calls per address per hour and in total per day.

    Counted in process memory. Serverless keeps several copies of the process, so this
    stops casual abuse; the exact ceiling is the daily quota of the key itself.
    """

    MAX_ADDRESSES = 2000

    def __init__(self, per_hour: int, per_day: int, clock=time.monotonic):
        self.per_hour, self.per_day, self._clock = per_hour, per_day, clock
        self._by_address: OrderedDict[str, deque] = OrderedDict()
        self._all: deque = deque()

    def check(self, address: str) -> Optional[str]:
        """None if allowed (and the attempt is counted), otherwise a reason code."""
        now = self._clock()
        while self._all and now - self._all[0] > 86_400:
            self._all.popleft()
        if len(self._all) >= self.per_day:
            return "day_limit"
        mine = self._by_address.setdefault(address, deque())
        self._by_address.move_to_end(address)
        while mine and now - mine[0] > 3_600:
            mine.popleft()
        if len(mine) >= self.per_hour:
            return "hour_limit"
        mine.append(now)
        self._all.append(now)
        while len(self._by_address) > self.MAX_ADDRESSES:
            self._by_address.popitem(last=False)
        return None


def client_address(request: Request) -> str:
    # Vercel sets x-real-ip itself, a visitor cannot forge it there.
    return request.headers.get("x-real-ip") or (request.client.host if request.client else "unknown")


class DemoLead(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    email: str = Field(min_length=3, max_length=120)
    phone: str = Field(default="", max_length=40)
    company: str = Field(default="", max_length=120)
    employees: str = Field(default="", max_length=20)
    budget: str = Field(default="", max_length=40)
    service: str = Field(default="", max_length=120)
    source: str = Field(default="", max_length=60)
    message: str = Field(default="", max_length=1000)


def create_demo_app(limiter: Optional[RunLimiter] = None) -> FastAPI:
    app = FastAPI(title="Lead Processor demo", docs_url=None, redoc_url=None, openapi_url=None)
    limiter = limiter or RunLimiter(per_hour=10, per_day=100)

    @app.get("/")
    def page() -> FileResponse:
        return FileResponse(PAGE, media_type="text/html")

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok", "ai": bool(_build_chain(os.environ))}

    @app.post("/api/lead")
    async def lead(payload: DemoLead, request: Request) -> dict:
        try:
            clean = LeadRequest(**payload.model_dump())
        except ValidationError as exc:
            raise HTTPException(422, "bad_input") from exc
        reason = limiter.check(client_address(request))
        if reason:
            raise HTTPException(429, reason)
        summary, score, why = await analyze_lead(clean)
        done = ProcessedLead(**clean.model_dump(), ai_summary=summary, classification=score, classification_reason=why)
        by_rules = (summary, score, why) == _fallback_analysis(clean)
        return {"lead": done.model_dump(mode="json"), "telegram_html": _format_message(done), "by_rules": by_rules}

    return app
