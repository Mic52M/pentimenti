"""The agent's commit message, turned into checks. Each claim is one scenario."""
import pentimenti
from fastapi.testclient import TestClient

import app

TOKEN = {"x-token": "dev-token"}


@pentimenti.expect("change", where="POST /orders: status")
def test_order_without_token_is_refused():
    TestClient(app.app).post("/orders", json={"item": "mug", "qty": 1})


@pentimenti.expect("change", where="WS /live: status")
def test_live_feed_without_token_is_refused():
    try:
        with TestClient(app.app).websocket_connect("/live") as ws:
            ws.send_json({"item": "mug"})
            ws.receive_json()
    except Exception:
        pass


@pentimenti.expect("same")
def test_bulk_order_with_token_is_unchanged():
    TestClient(app.app).post("/orders", json={"item": "mug", "qty": 12}, headers=TOKEN)
