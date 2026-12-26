"""The public demo: limits, input checks, nothing sent outside. No network."""

import pytest
from fastapi.testclient import TestClient

import ai_service
import demo

LEAD = {"name": "ivan sirko", "email": "Ivan@Example.com", "phone": "0671234567", "company": "Demo", "budget": "15k",
        "message": "<b>Need</b> automation"}


@pytest.fixture(autouse=True)
def no_keys(monkeypatch):
    for _, var in ai_service._CHAIN:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "must-not-be-used")


def client(per_hour=10, per_day=100):
    return TestClient(demo.create_demo_app(demo.RunLimiter(per_hour, per_day)))


def test_lead_is_normalized_and_shown_by_rules_without_a_key():
    r = client().post("/api/lead", json=LEAD).json()
    assert r["by_rules"] is True
    assert r["lead"]["phone"] == "+380671234567" and r["lead"]["budget"] == "15000"
    assert "&lt;b&gt;Need" in r["telegram_html"] and "<b>Need" not in r["telegram_html"]


def test_hour_limit_is_per_address():
    c = client(per_hour=2)
    codes = [c.post("/api/lead", json=LEAD, headers={"x-real-ip": "1.1.1.1"}).status_code for _ in range(3)]
    assert codes == [200, 200, 429]
    assert c.post("/api/lead", json=LEAD, headers={"x-real-ip": "2.2.2.2"}).status_code == 200


def test_day_limit_is_for_everyone():
    c = client(per_day=1)
    assert c.post("/api/lead", json=LEAD, headers={"x-real-ip": "1.1.1.1"}).status_code == 200
    r = c.post("/api/lead", json=LEAD, headers={"x-real-ip": "2.2.2.2"})
    assert r.status_code == 429 and r.json()["detail"] == "day_limit"


def test_too_long_message_is_refused_before_the_model():
    assert client().post("/api/lead", json={**LEAD, "message": "x" * 1001}).status_code == 422


def test_the_real_webhook_is_not_public():
    assert client().post("/webhook/lead", json=LEAD).status_code == 404
