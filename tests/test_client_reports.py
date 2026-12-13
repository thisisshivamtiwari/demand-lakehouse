"""Per-client reports: client from the key only, figures that reconcile, screenshot readings checked or unknown. No Spark."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from demand_lakehouse.marketing import acceptance, api, clients, screenshots, synth

WEEK = "2026-11-16"


@pytest.fixture
def data(tmp_path) -> Path:
    synth.write(tmp_path, seed=1)
    return tmp_path


@pytest.fixture
def http(data) -> TestClient:
    return TestClient(api.create_app(data))


def auth(c: str) -> dict:
    return {"Authorization": f"Bearer {clients.demo_key(c)}"}


def test_client_comes_from_the_key_not_the_request(data, http):
    r = http.get("/report", params={"week": WEEK, "client": "shop"}, headers={**auth("hotel"), "X-Client": "clinic"})
    assert r.status_code == 200 and r.json()["business"] == "hotel"
    assert r.json() == json.loads(json.dumps(clients.client_report(data, "hotel", WEEK)))


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer dl-demo-nobody"}, {"Authorization": "Bearer DL-DEMO-HOTEL"}])
def test_bad_keys_are_refused(http, headers):
    assert http.get("/report", params={"week": WEEK}, headers=headers).status_code == 401


def test_upload_lands_in_the_keys_folder_whatever_the_body_says(data, http):
    body = {"week": WEEK, "text": '{"week_start": "2026-11-16"}', "client": "shop"}
    r = http.post("/screenshots", json=body, headers=auth("clinic"))
    assert r.status_code == 200 and r.json()["client"] == "clinic"
    assert clients.screenshot_path(data, "clinic", WEEK).exists()
    assert not clients.screenshot_path(data, "shop", WEEK).exists()


def test_week_cannot_escape_the_client_folder(http):
    body = {"week": "../../shop/x", "text": "{}"}
    assert http.post("/screenshots", json=body, headers=auth("hotel")).status_code == 422


def test_report_reconciles_with_the_csv_files(data):
    for c in clients.CLIENTS:
        rep = clients.client_report(data, c, WEEK)
        assert acceptance.reconcile(rep, acceptance.recompute(data / c, WEEK)) == []


def test_reconcile_notices_a_wrong_figure(data):
    rep = clients.client_report(data, "hotel", WEEK)
    rep["campaigns"][0]["spend"] += 0.01
    assert any("spend" in b for b in acceptance.reconcile(rep, acceptance.recompute(data / "hotel", WEEK)))


def reading(**kw) -> str:
    base = {"week_start": WEEK, "total_spend": 100.0, "total_clicks": 400, "total_leads": 8, "cost_per_lead": 12.5}
    return json.dumps(base | {"revenue": 900.0} | kw)


def test_clean_reading_is_used_except_clicks():
    f = screenshots.check(reading(), WEEK)["figures"]
    assert [f[k]["status"] for k in ("spend", "leads", "cpl")] == [screenshots.CHECKED] * 3
    assert f["revenue"]["status"] == screenshots.SINGLE_READ and f["clicks"]["status"] == screenshots.UNKNOWN


def test_messy_format_is_normalised_and_none_string_is_null():
    text = reading(week_start="16 Nov 2026", total_spend="£100.00", total_leads="8", cost_per_lead="£12.50", revenue="None")
    f = screenshots.check(text, WEEK)["figures"]
    assert f["spend"]["value"] == 100.0 and f["revenue"]["value"] is None and f["revenue"]["status"] == screenshots.NOT_SHOWN


@pytest.mark.parametrize(
    "bad",
    [
        {"week_start": "2026-11-09"},
        {"week_start": "2026-16-11"},
        {"total_spend": 400},
        {"total_leads": 6},
        {"cost_per_lead": 17.1},
        {"revenue": 100.0},
        {"total_spend": "lots"},
    ],
)
def test_a_failed_check_leaves_nothing_used(bad):
    f = screenshots.check(reading(**bad), WEEK)["figures"]
    assert not any(screenshots.used(x) for x in f.values())


def test_shifted_figures_do_not_pass_revenue_on():
    # the 850M failure from the first acceptance run: clicks into spend, the real spend into revenue
    text = reading(total_spend=400, revenue=100.0)
    f = screenshots.check(text.replace('"revenue": 100.0', '"revenue": 99.0'), WEEK)["figures"]
    assert f["revenue"]["status"] == screenshots.UNKNOWN


def test_not_json_is_unknown():
    f = screenshots.check("The report shows spend of £100.", WEEK)["figures"]
    assert all(x["status"] == screenshots.UNKNOWN for x in f.values())


def test_markdown_shows_the_screenshot_block(data, http):
    http.post("/screenshots", json={"week": WEEK, "text": reading(), "model": "test"}, headers=auth("shop"))
    md = http.get("/report.md", params={"week": WEEK}, headers=auth("shop")).text
    assert "Forwarded screenshot, read by test" in md and "| clicks | - | unknown |" in md
