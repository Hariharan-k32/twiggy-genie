"""Routes for the Genie web app: chat stream, cart, live order tracking, static files."""
import asyncio
import json
from pathlib import Path

from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, StreamingResponse

from app import agent, auth, db, shop
from app.rules import ShopError

WEB = Path(__file__).resolve().parent.parent / "web"
FILES = {"/": "index.html", "/app.js": "app.js", "/style.css": "style.css"}


def bearer(request: Request) -> tuple[str, int | None]:
    header = request.headers.get("authorization", "")
    token = header[7:].strip() if header[:7].lower() == "bearer " else ""
    return token, auth.user_for_token(token) if token else None


async def health(request: Request):
    try:
        db.one("SELECT 1 AS ok")
    except Exception:
        return JSONResponse({"ok": False}, status_code=503)
    return JSONResponse({"ok": True})


def sse(event: dict) -> str:
    return f"data: {json.dumps(event)}\n\n"


async def static(request: Request):
    return FileResponse(WEB / FILES[request.url.path])


async def cart(request: Request):
    _, user_id = bearer(request)
    if user_id is None:
        return JSONResponse({"error": "log in first"}, 401)
    return JSONResponse(shop.view_cart(user_id))


async def chat(request: Request):
    token, user_id = bearer(request)
    if user_id is None:
        return JSONResponse({"error": "log in first"}, 401)
    try:
        text = str((await request.json())["message"]).strip()[:1000]
    except (ValueError, KeyError, TypeError):
        return JSONResponse({"error": "bad request"}, 400)
    queue: asyncio.Queue = asyncio.Queue()

    async def work():
        try:
            await agent.run_turn(token, user_id, text, queue.put)
        except Exception as error:  # log it; never send internals to the browser
            print("chat failed:", repr(error))
            await queue.put({"type": "text", "text": "Something went wrong. Please try again."})
        await queue.put(None)

    async def stream():
        task = asyncio.create_task(work())
        while (event := await queue.get()) is not None:
            yield sse(event)
        await task

    return StreamingResponse(stream(), media_type="text/event-stream")


async def track(request: Request):
    _, user_id = bearer(request)
    order_id = request.path_params["order_id"]
    try:
        if user_id is None:
            raise ShopError("log in first")
        shop.track_order(user_id, order_id)
    except (ShopError, OverflowError):
        return JSONResponse({"error": "order not found"}, 404)

    async def stream():
        last = ""
        while last not in ("DELIVERED", "CANCELLED"):
            status = shop.track_order(user_id, order_id)["status"]
            if status != last:
                last = status
                yield sse({"order_id": order_id, "status": status})
            await asyncio.sleep(3)

    return StreamingResponse(stream(), media_type="text/event-stream")


def register(mcp) -> None:
    for path in FILES:
        mcp.custom_route(path, methods=["GET"])(static)
    mcp.custom_route("/healthz", methods=["GET"])(health)
    mcp.custom_route("/api/cart", methods=["GET"])(cart)
    mcp.custom_route("/api/chat", methods=["POST"])(chat)
    mcp.custom_route("/api/orders/{order_id:int}/events", methods=["GET"])(track)
