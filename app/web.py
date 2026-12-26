"""Routes for the Genie web app: chat stream, cart, live order tracking, static files."""
import asyncio
import json
import os
import re
import traceback
from datetime import datetime, timezone
from pathlib import Path

from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response, StreamingResponse

from app import agent, auth, db, shop
from app.images import IMAGE_FILES
from app.llm import ModelBusy
from app.rules import ShopError

WEB = Path(__file__).resolve().parent.parent / "web"
FILES = {"/": "index.html", "/app.js": "app.js", "/style.css": "style.css",
         "/favicon.svg": "favicon.svg"}
# Public site URL used by robots.txt, sitemap.xml, the canonical Link header and IndexNow.
PUBLIC_URL = (os.getenv("BASE_URL") or os.getenv("RENDER_EXTERNAL_URL")
              or "https://twiggy-genie-k32.onrender.com").rstrip("/")
# Public ownership key for IndexNow (not a secret; served at /<key>.txt).
INDEXNOW_KEY = "9f3b7c2e5a1d4e6f8b0c2d4e6f8a1b3c"
FONT_NAMES = {"jakarta-latin.woff2", "jakarta-latin-ext.woff2"}

# Search engines and AI crawlers get everything they need without running JavaScript.
ROBOTS_TXT = (
    "User-agent: *\n"
    "Allow: /\n"
    "Disallow: /api/\n"
    "Disallow: /mcp\n"
    "Disallow: /g/\n"
    "\n"
    f"Sitemap: {PUBLIC_URL}/sitemap.xml\n"
)


EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def valid_email(email: str) -> bool:
    return bool(email) and len(email) <= 254 and EMAIL_PATTERN.fullmatch(email) is not None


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


def _has_model_busy(error: BaseException) -> bool:
    """True when ModelBusy is buried inside anyio/ExceptionGroup wrappers."""
    if isinstance(error, ModelBusy):
        return True
    inner = getattr(error, "exceptions", None)
    return bool(inner) and any(_has_model_busy(child) for child in inner)


async def static(request: Request):
    # Always revalidate the single-page app and its assets so a cached app.js/style.css
    # can never be mixed with new HTML after a deploy.
    path = request.url.path
    headers = {"Cache-Control": "no-store, max-age=0"}
    if path == "/":
        headers["Link"] = f'<{PUBLIC_URL}/>; rel="canonical"'
    return FileResponse(WEB / FILES[path], headers=headers)


async def robots_txt(request: Request):
    return Response(ROBOTS_TXT, media_type="text/plain; charset=utf-8",
                    headers={"Cache-Control": "public, max-age=3600"})


async def sitemap_xml(request: Request):
    today = datetime.now(timezone.utc).date().isoformat()
    body = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        "  <url>\n"
        f"    <loc>{PUBLIC_URL}/</loc>\n"
        f"    <lastmod>{today}</lastmod>\n"
        "    <changefreq>daily</changefreq>\n"
        "    <priority>1.0</priority>\n"
        "  </url>\n"
        "</urlset>\n"
    )
    return Response(body, media_type="application/xml; charset=utf-8",
                    headers={"Cache-Control": "public, max-age=3600"})


async def web_manifest(request: Request):
    data = {
        "name": "Twiggy Genie — AI food ordering",
        "short_name": "Twiggy Genie",
        "description": "Diet-safe food ordering with an AI food concierge across six Indian cities.",
        "start_url": "/",
        "scope": "/",
        "display": "standalone",
        "background_color": "#ffffff",
        "theme_color": "#ff5200",
        "icons": [{"src": "/favicon.svg", "sizes": "any", "type": "image/svg+xml", "purpose": "any"}],
    }
    return JSONResponse(data, media_type="application/manifest+json",
                        headers={"Cache-Control": "public, max-age=3600"})


async def font_file(request: Request):
    name = request.path_params["filename"]
    if name not in FONT_NAMES:
        return JSONResponse({"error": "not found"}, 404)
    path = WEB / "fonts" / name
    if not path.is_file():
        return JSONResponse({"error": "not found"}, 404)
    return FileResponse(path, media_type="font/woff2",
                        headers={"Cache-Control": "public, max-age=604800"})


async def indexnow_key(request: Request):
    return Response(INDEXNOW_KEY, media_type="text/plain; charset=utf-8",
                    headers={"Cache-Control": "public, max-age=3600"})


IMAGE_NAME = re.compile(r"^[a-z0-9_]+\.(?:jpg|jpeg|png|svg)$")


async def image_file(request: Request):
    """Serve only the credited local food photos (no path traversal, no remote URLs)."""
    name = request.path_params["filename"]
    if not IMAGE_NAME.fullmatch(name) or f"/images/{name}" not in IMAGE_FILES:
        return JSONResponse({"error": "not found"}, 404)
    path = WEB / "images" / name
    if not path.is_file():
        return JSONResponse({"error": "not found"}, 404)
    return FileResponse(path, headers={"Cache-Control": "public, max-age=86400"})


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
    return JSONResponse({"user_id": user_id, "email": row["email"], "diet": row["diet"],
                         "allergens": json.loads(row["allergens"] or "[]"),
                         "city": row["city"], "budget": row["budget"], "address": row["address"]})


async def location(request: Request):
    """Pin the logged-in user's browser coordinates. Only lat/lng are read; address is never accepted."""
    _, user_id = bearer(request)
    if user_id is None:
        return JSONResponse({"error": "log in first"}, 401)
    try:
        body = await request.json()
        result = shop.set_location(user_id, body["lat"], body["lng"])
    except ShopError as error:
        return JSONResponse({"error": str(error)}, 400)
    except (ValueError, KeyError, TypeError, AttributeError, json.JSONDecodeError):
        return JSONResponse({"error": "bad request"}, 400)
    return JSONResponse(result)


async def cart(request: Request):
    _, user_id = bearer(request)
    if user_id is None:
        return JSONResponse({"error": "log in first"}, 401)
    return JSONResponse(cart_with_restaurant(user_id))


async def suggestions(request: Request):
    _, user_id = bearer(request)
    if user_id is None:
        return JSONResponse({"error": "log in first"}, 401)
    return JSONResponse(shop.meal_suggestions(user_id))


async def filters(request: Request):
    """Quick filter chips: under 200, under 30 min, rating 4+, spicy (combinable)."""
    _, user_id = bearer(request)
    if user_id is None:
        return JSONResponse({"error": "log in first"}, 401)
    keys = [part for value in request.query_params.getlist("filter") for part in value.split(",")]
    try:
        result = shop.quick_filter(user_id, keys)
    except ShopError as error:
        return JSONResponse({"error": str(error)}, 400)
    return JSONResponse(result)


async def reorder(request: Request):
    """Rebuild the cart from the latest order, re-checked against the current profile."""
    _, user_id = bearer(request)
    if user_id is None:
        return JSONResponse({"error": "log in first"}, 401)
    try:
        cart = shop.reorder_last(user_id)
    except ShopError as error:
        return JSONResponse({"error": str(error)}, 400)
    return JSONResponse({**cart_with_restaurant(user_id), "from_order": cart["from_order"],
                         "skipped": cart["skipped"]})


def _group_error(error: ShopError) -> JSONResponse:
    message = str(error)
    return JSONResponse({"error": message}, 403 if "only the group owner" in message else 400)


async def restaurants(request: Request):
    _, user_id = bearer(request)
    if user_id is None:
        return JSONResponse({"error": "log in first"}, 401)
    row = db.one("SELECT city FROM users WHERE id=?", user_id)
    listed = shop.list_restaurants(user_id)
    return JSONResponse({"restaurants": listed, "city": row["city"] if row else "", "count": len(listed)})


async def restaurant_menu(request: Request):
    """Full safe menu of one restaurant with photos, for the deterministic browse view."""
    _, user_id = bearer(request)
    if user_id is None:
        return JSONResponse({"error": "log in first"}, 401)
    try:
        data = shop.browse_menu(user_id, str(request.path_params["restaurant_id"]))
    except ShopError as error:
        return JSONResponse({"error": str(error)}, 400)
    return JSONResponse(data)


async def search_dishes(request: Request):
    """Dish/restaurant search for the web app. Works without the model."""
    _, user_id = bearer(request)
    if user_id is None:
        return JSONResponse({"error": "log in first"}, 401)
    query = str(request.query_params.get("q", "")).strip()[:80]
    return JSONResponse(shop.browse_search(user_id, query))


async def group_create(request: Request):
    _, user_id = bearer(request)
    if user_id is None:
        return JSONResponse({"error": "log in first"}, 401)
    try:
        body = await request.json()
        group = shop.create_group(user_id, str(body["restaurant_id"]))
    except ShopError as error:
        return _group_error(error)
    except (ValueError, KeyError, TypeError, AttributeError, json.JSONDecodeError):
        return JSONResponse({"error": "bad request"}, 400)
    return JSONResponse(group)


async def group_get(request: Request):
    _, user_id = bearer(request)
    if user_id is None:
        return JSONResponse({"error": "log in first"}, 401)
    try:
        group = shop._group_summary(request.path_params["group_id"], user_id)
    except ShopError as error:
        return _group_error(error)
    return JSONResponse(group)


async def group_join(request: Request):
    _, user_id = bearer(request)
    if user_id is None:
        return JSONResponse({"error": "log in first"}, 401)
    try:
        group = shop.join_group(user_id, request.path_params["group_id"])
    except ShopError as error:
        return _group_error(error)
    return JSONResponse(group)


async def group_items(request: Request):
    _, user_id = bearer(request)
    if user_id is None:
        return JSONResponse({"error": "log in first"}, 401)
    try:
        body = await request.json()
        group = shop.add_group_item(request.path_params["group_id"], user_id, str(body["dish_id"]),
                                    int(body.get("quantity", 1)), str(body.get("mode", "add")))
    except ShopError as error:
        return _group_error(error)
    except (ValueError, KeyError, TypeError, AttributeError, json.JSONDecodeError):
        return JSONResponse({"error": "bad request"}, 400)
    return JSONResponse(group)


async def group_remove(request: Request):
    _, user_id = bearer(request)
    if user_id is None:
        return JSONResponse({"error": "log in first"}, 401)
    try:
        body = await request.json()
        group = shop.remove_group_item(request.path_params["group_id"], user_id,
                                       str(body["dish_id"]), body.get("member_id"))
    except ShopError as error:
        return _group_error(error)
    except (ValueError, KeyError, TypeError, AttributeError, json.JSONDecodeError):
        return JSONResponse({"error": "bad request"}, 400)
    return JSONResponse(group)


async def group_menu(request: Request):
    _, user_id = bearer(request)
    if user_id is None:
        return JSONResponse({"error": "log in first"}, 401)
    try:
        menu = shop.group_menu(user_id, request.path_params["group_id"])
    except ShopError as error:
        return _group_error(error)
    return JSONResponse(menu)


async def group_confirm(request: Request):
    _, user_id = bearer(request)
    if user_id is None:
        return JSONResponse({"error": "log in first"}, 401)
    try:
        try:
            body = await request.json()
        except (ValueError, json.JSONDecodeError):
            body = {}
        if not isinstance(body, dict):
            body = {}
        group = shop.confirm_group_order(user_id, request.path_params["group_id"],
                                         bool(body.get("confirm_high_value", False)))
    except ShopError as error:
        return _group_error(error)
    return JSONResponse(group)


async def group_page(request: Request):
    """Share links (/g/<id>) open the single-page app, which then shows the group panel."""
    return FileResponse(WEB / "index.html", headers={"Cache-Control": "no-store, max-age=0"})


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


async def cart_replace(request: Request):
    """Start a fresh cart with one dish after the user confirms replacing another
    restaurant's cart. Same safety checks as /api/cart/item; MCP rules stay unchanged."""
    _, user_id = bearer(request)
    if user_id is None:
        return JSONResponse({"error": "log in first"}, 401)
    try:
        body = await request.json()
        shop.replace_cart(user_id, str(body["dish_id"]), int(body.get("quantity", 1)))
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
    ratings = {r["order_id"]: {"stars": r["stars"], "note": r["note"]} for r in
               db.all_rows("SELECT order_id, stars, note FROM order_ratings WHERE user_id=?", user_id)}
    result = []
    for row in rows:
        order = shop.track_order(user_id, row["id"])
        order["restaurant_name"] = names.get(row["restaurant_id"])
        order["rating"] = ratings.get(row["id"])
        result.append(order)
    return JSONResponse({"orders": result})


async def rate_order(request: Request):
    """Rate one of the user's own delivered orders."""
    _, user_id = bearer(request)
    if user_id is None:
        return JSONResponse({"error": "log in first"}, 401)
    try:
        body = await request.json()
        if not isinstance(body, dict):
            raise ValueError
        rating = shop.rate_order(user_id, request.path_params["order_id"], body.get("stars"),
                                 body.get("note", ""))
    except ShopError as error:
        if str(error) == "order not found":
            return JSONResponse({"error": "order not found"}, 404)
        return JSONResponse({"error": str(error)}, 400)
    except (ValueError, KeyError, TypeError, AttributeError, json.JSONDecodeError):
        return JSONResponse({"error": "bad request"}, 400)
    return JSONResponse(rating)


async def favorites(request: Request):
    _, user_id = bearer(request)
    if user_id is None:
        return JSONResponse({"error": "log in first"}, 401)
    return JSONResponse(shop.list_favorites(user_id))


async def favorite_set(request: Request):
    """Save or remove a favourite dish (only dishes safe for the profile can be saved)."""
    _, user_id = bearer(request)
    if user_id is None:
        return JSONResponse({"error": "log in first"}, 401)
    try:
        body = await request.json()
        if not isinstance(body, dict):
            raise ValueError
        favorite = body.get("favorite", True)
        if not isinstance(favorite, bool):
            raise ShopError("favorite must be true or false")
        result = shop.set_favorite(user_id, str(body["dish_id"]), favorite)
    except ShopError as error:
        return JSONResponse({"error": str(error)}, 400)
    except (ValueError, KeyError, TypeError, AttributeError, json.JSONDecodeError):
        return JSONResponse({"error": "bad request"}, 400)
    return JSONResponse(result)


async def spending_insights(request: Request):
    _, user_id = bearer(request)
    if user_id is None:
        return JSONResponse({"error": "log in first"}, 401)
    return JSONResponse(shop.insights(user_id))


async def update_profile(request: Request):
    """Edit diet, allergens and budget. City and address cannot be changed here."""
    _, user_id = bearer(request)
    if user_id is None:
        return JSONResponse({"error": "log in first"}, 401)
    try:
        body = await request.json()
        if not isinstance(body, dict):
            raise ValueError
        result = shop.update_profile(user_id, body)
    except ShopError as error:
        return JSONResponse({"error": str(error)}, 400)
    except (ValueError, KeyError, TypeError, AttributeError, json.JSONDecodeError):
        return JSONResponse({"error": "bad request"}, 400)
    return JSONResponse(result)


async def forgot_start(request: Request):
    """Start a password reset from the login page.

    When an email provider is configured, a 6-digit code is emailed (OTP-level reset).
    Otherwise the user verifies the saved city and delivery address, so existing
    accounts work without any pre-set recovery question."""
    try:
        body = await request.json()
        if not isinstance(body, dict):
            raise ValueError
        email = str(body["email"]).strip().lower()
        if not valid_email(email):
            raise ShopError("enter a valid email address")
        result = auth.start_reset(email)
    except auth.ResetError as error:
        headers = {"Retry-After": str(error.retry_after)} if error.retry_after else None
        return JSONResponse({"error": str(error)}, error.status_code, headers=headers)
    except ShopError as error:
        return JSONResponse({"error": str(error)}, 400)
    except (ValueError, KeyError, TypeError, AttributeError, json.JSONDecodeError):
        return JSONResponse({"error": "bad request"}, 400)
    return JSONResponse(result)


async def forgot_resend(request: Request):
    """Email a fresh reset code on the same challenge (60-second cool-down)."""
    try:
        body = await request.json()
        if not isinstance(body, dict):
            raise ValueError
        challenge_id = str(body["challenge_id"]).strip()
        if not challenge_id:
            raise ShopError("reset request is invalid or expired; start again")
        result = auth.resend_reset(challenge_id)
    except auth.ResetError as error:
        headers = {"Retry-After": str(error.retry_after)} if error.retry_after else None
        return JSONResponse({"error": str(error)}, error.status_code, headers=headers)
    except ShopError as error:
        return JSONResponse({"error": str(error)}, 400)
    except (ValueError, KeyError, TypeError, AttributeError, json.JSONDecodeError):
        return JSONResponse({"error": "bad request"}, 400)
    return JSONResponse(result)


async def forgot_reset(request: Request):
    """Set a new password after verifying the emailed code or the saved city and address.
    A successful reset signs out every existing session."""
    try:
        body = await request.json()
        if not isinstance(body, dict):
            raise ValueError
        if "challenge_id" in body or "code" in body:
            result = auth.reset_with_otp(body.get("challenge_id"), body.get("code"),
                                         body.get("new_password"))
        else:
            email = str(body["email"]).strip().lower()
            if not valid_email(email):
                raise ShopError("enter a valid email address")
            result = auth.reset_with_address(email, body.get("address"),
                                             body.get("new_password"), body.get("city"))
    except auth.ResetError as error:
        headers = {"Retry-After": str(error.retry_after)} if error.retry_after else None
        return JSONResponse({"error": str(error)}, error.status_code, headers=headers)
    except ShopError as error:
        return JSONResponse({"error": str(error)}, 400)
    except (ValueError, KeyError, TypeError, AttributeError, json.JSONDecodeError):
        return JSONResponse({"error": "bad request"}, 400)
    return JSONResponse(result)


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
        except ModelBusy:  # every model is rate limited; retrying later will work
            print("chat busy: model API rate limited or unavailable")
            await queue.put({"type": "text",
                             "text": "Genie is a little busy right now — please try again in a few seconds."})
        except Exception as error:
            if _has_model_busy(error):
                # anyio task groups (used by the MCP client session) wrap errors in an
                # ExceptionGroup; a nested rate-limit must still show the busy notice.
                print("chat busy: model API rate limited or unavailable")
                await queue.put({"type": "text",
                                 "text": "Genie is a little busy right now — please try again in a few seconds."})
            else:  # log it; never send internals to the browser
                traceback.print_exc()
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
    mcp.custom_route("/robots.txt", methods=["GET"])(robots_txt)
    mcp.custom_route("/sitemap.xml", methods=["GET"])(sitemap_xml)
    mcp.custom_route("/site.webmanifest", methods=["GET"])(web_manifest)
    mcp.custom_route("/fonts/{filename}", methods=["GET"])(font_file)
    mcp.custom_route(f"/{INDEXNOW_KEY}.txt", methods=["GET"])(indexnow_key)
    mcp.custom_route("/images/{filename}", methods=["GET"])(image_file)
    mcp.custom_route("/api/me", methods=["GET"])(me)
    mcp.custom_route("/api/location", methods=["POST"])(location)
    mcp.custom_route("/api/cart", methods=["GET"])(cart)
    mcp.custom_route("/api/cart/item", methods=["POST"])(cart_item)
    mcp.custom_route("/api/cart/replace", methods=["POST"])(cart_replace)
    mcp.custom_route("/api/reorder", methods=["POST"])(reorder)
    mcp.custom_route("/api/suggestions", methods=["GET"])(suggestions)
    mcp.custom_route("/api/filters", methods=["GET"])(filters)
    mcp.custom_route("/api/restaurants", methods=["GET"])(restaurants)
    mcp.custom_route("/api/restaurants/{restaurant_id}/menu", methods=["GET"])(restaurant_menu)
    mcp.custom_route("/api/search", methods=["GET"])(search_dishes)
    mcp.custom_route("/api/groups", methods=["POST"])(group_create)
    mcp.custom_route("/api/groups/{group_id}", methods=["GET"])(group_get)
    mcp.custom_route("/api/groups/{group_id}/join", methods=["POST"])(group_join)
    mcp.custom_route("/api/groups/{group_id}/items", methods=["POST"])(group_items)
    mcp.custom_route("/api/groups/{group_id}/items/remove", methods=["POST"])(group_remove)
    mcp.custom_route("/api/groups/{group_id}/menu", methods=["GET"])(group_menu)
    mcp.custom_route("/api/groups/{group_id}/confirm", methods=["POST"])(group_confirm)
    mcp.custom_route("/g/{group_id}", methods=["GET"])(group_page)
    mcp.custom_route("/api/chat", methods=["POST"])(chat)
    mcp.custom_route("/api/orders", methods=["GET"])(orders)
    mcp.custom_route("/api/orders/{order_id:int}/rating", methods=["POST"])(rate_order)
    mcp.custom_route("/api/orders/{order_id:int}/cancel", methods=["POST"])(cancel)
    mcp.custom_route("/api/orders/{order_id:int}/events", methods=["GET"])(track)
    mcp.custom_route("/api/favourites", methods=["GET"])(favorites)
    mcp.custom_route("/api/favourites", methods=["POST"])(favorite_set)
    mcp.custom_route("/api/insights", methods=["GET"])(spending_insights)
    mcp.custom_route("/api/profile", methods=["POST"])(update_profile)
    mcp.custom_route("/api/forgot/start", methods=["POST"])(forgot_start)
    mcp.custom_route("/api/forgot/resend", methods=["POST"])(forgot_resend)
    mcp.custom_route("/api/forgot/reset", methods=["POST"])(forgot_reset)
