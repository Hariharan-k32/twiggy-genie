"""Routes for the Genie web app: chat stream, cart, live order tracking, static files."""
import asyncio
import json
from pathlib import Path

from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, StreamingResponse

from app import agent, auth, db, shop
from app.rules import ShopError

WEB = Path(__file__).resolve().parent.parent / "web"
FILES = {"/": "index.html", "/app.js": "app.js", "/style.css": "style.css",
         "/favicon.svg": "favicon.svg"}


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


def cart_with_restaurant(user_id: int) -> dict:
    cart = shop.view_cart(user_id)
    name = None
    if cart["restaurant_id"]:
        row = db.one("SELECT name FROM restaurants WHERE id=?", cart["restaurant_id"])
        name = row["name"] if row else None
    cart["restaurant_name"] = name
    return cart


async def me(request: Request):
    _, user_id = bearer(request)
    if user_id is None:
        return JSONResponse({"error": "log in first"}, 401)
    row = db.one("SELECT email, diet, allergens, city, budget, address FROM users WHERE id=?", user_id)
    if row is None:
        return JSONResponse({"error": "log in first"}, 401)
    return JSONResponse({"email": row["email"], "diet": row["diet"], "allergens": json.loads(row["allergens"] or "[]"),
                         "city": row["city"], "budget": row["budget"], "address": row["address"]})


async def cart(request: Request):
    _, user_id = bearer(request)
    if user_id is None:
        return JSONResponse({"error": "log in first"}, 401)
    return JSONResponse(cart_with_restaurant(user_id))


async def cart_item(request: Request):
    """Change the quantity of one cart line from the UI (same rules as the MCP add_to_cart tool)."""
    _, user_id = bearer(request)
    if user_id is None:
        return JSONResponse({"error": "log in first"}, 401)
    try:
        body = await request.json()
        shop.add_to_cart(user_id, str(body["dish_id"]), int(body.get("quantity", 1)),
                         str(body.get("mode", "add")))
    except ShopError as error:
        return JSONResponse({"error": str(error)}, 400)
    except (ValueError, KeyError, TypeError, AttributeError, json.JSONDecodeError):
        return JSONResponse({"error": "bad request"}, 400)
    return JSONResponse(cart_with_restaurant(user_id))


async def orders(request: Request):
    _, user_id = bearer(request)
    if user_id is None:
        return JSONResponse({"error": "log in first"}, 401)
    rows = db.all_rows("SELECT id, restaurant_id FROM orders WHERE user_id=? ORDER BY id DESC LIMIT 10", user_id)
    if not rows:
        return JSONResponse({"orders": []})
    names = {r["id"]: r["name"] for r in db.all_rows("SELECT id, name FROM restaurants")}
    result = []
    for row in rows:
        order = shop.track_order(user_id, row["id"])
        order["restaurant_name"] = names.get(row["restaurant_id"])
        result.append(order)
    return JSONResponse({"orders": result})


async def cancel(request: Request):
    _, user_id = bearer(request)
    if user_id is None:
        return JSONResponse({"error": "log in first"}, 401)
    try:
        order = shop.cancel_order(user_id, request.path_params["order_id"])
    except (ShopError, OverflowError) as error:
        return JSONResponse({"error": str(error)}, 400)
    return JSONResponse(order)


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
    mcp.custom_route("/api/me", methods=["GET"])(me)
    mcp.custom_route("/api/cart", methods=["GET"])(cart)
    mcp.custom_route("/api/cart/item", methods=["POST"])(cart_item)
    mcp.custom_route("/api/chat", methods=["POST"])(chat)
    mcp.custom_route("/api/orders", methods=["GET"])(orders)
    mcp.custom_route("/api/orders/{order_id:int}/cancel", methods=["POST"])(cancel)
    mcp.custom_route("/api/orders/{order_id:int}/events", methods=["GET"])(track)
