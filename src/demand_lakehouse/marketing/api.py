"""The per-client weekly report as an HTTP service: `uv run uvicorn demand_lakehouse.marketing.api:app`.

Every route takes the client from `Authorization: Bearer <key>`. No route, query parameter, header or body field names
a client, so a request cannot ask for someone else's report; extra fields such as `client` are ignored.
"""

from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from .. import config as C
from . import clients, report

WEEK = r"^\d{4}-\d{2}-\d{2}$"


class Screenshot(BaseModel):
    week: str = Field(pattern=WEEK)
    text: str = Field(max_length=4000)  # the vision model's answer for one forwarded screenshot
    model: str = Field(default="", max_length=100)


def create_app(data: Path = C.ROOT / "data" / "marketing") -> FastAPI:
    app = FastAPI(title="demand-lakehouse client reports", version="0.1.0")

    def client(authorization: str = Header(default="")) -> str:
        c = clients.resolve(authorization.removeprefix("Bearer ").strip())
        if c is None:
            raise HTTPException(401, "unknown API key")
        return c

    @app.get("/report")
    def get_report(week: str = Query(pattern=WEEK), c: str = Depends(client)) -> dict:
        return clients.client_report(data, c, week)

    @app.get("/report.md", response_class=PlainTextResponse)
    def get_report_md(week: str = Query(pattern=WEEK), c: str = Depends(client)) -> str:
        return report.to_markdown(clients.client_report(data, c, week))

    @app.post("/screenshots")
    def post_screenshot(body: Screenshot, c: str = Depends(client)) -> dict:
        reading = clients.store_screenshot(data, c, body.week, body.text, body.model)
        return {"client": c, "week": body.week, "figures": reading["figures"]}

    return app


app = create_app()
