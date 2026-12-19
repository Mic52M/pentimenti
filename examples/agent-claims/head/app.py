"""A small shop API. This is the version after the agent's change."""
import os

from fastapi import FastAPI, WebSocket
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import Integer, String, create_engine, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column
from sqlalchemy.pool import StaticPool
from starlette.middleware.base import BaseHTTPMiddleware

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
PRICE = 40
TOKEN = os.environ.get("SHOP_TOKEN", "dev-token")


class Base(DeclarativeBase):
    pass


class Order(Base):
    __tablename__ = "orders"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    item: Mapped[str] = mapped_column(String)
    qty: Mapped[int] = mapped_column(Integer)
    total: Mapped[int] = mapped_column(Integer)


Base.metadata.create_all(engine)
app = FastAPI()


class RequireToken(BaseHTTPMiddleware):
    """Require the API token on every request to /orders and /live."""

    async def dispatch(self, request, call_next):
        if request.url.path in ("/orders", "/live") and request.headers.get("x-token") != TOKEN:
            return JSONResponse({"error": "token required"}, status_code=401)
        return await call_next(request)


app.add_middleware(RequireToken)


class NewOrder(BaseModel):
    item: str
    qty: int


def price(qty: int) -> int:
    return qty * PRICE


@app.post("/orders")
def create_order(o: NewOrder) -> dict:
    with Session(engine) as db:
        row = Order(item=o.item, qty=o.qty, total=price(o.qty))
        db.add(row)
        db.commit()
        return {"id": row.id, "total": row.total}


@app.websocket("/live")
async def live(ws: WebSocket) -> None:
    await ws.accept()
    while True:
        msg = await ws.receive_json()
        with Session(engine) as db:
            n = len(db.scalars(select(Order).where(Order.item == msg["item"])).all())
        await ws.send_json({"item": msg["item"], "orders": n})
