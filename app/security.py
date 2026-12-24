"""Rate limits, request size limit and security headers, as one small ASGI middleware."""
import time
from collections import defaultdict, deque

from starlette.responses import JSONResponse

# path -> requests allowed per minute per client
LIMITS = {"/api/login": 10, "/api/signup": 10, "/api/eval/token": 120, "/api/chat": 30,
          "/api/cart/item": 120, "/api/cart/replace": 60, "/api/location": 20, "/api/reorder": 30, "/api/groups": 30,
          "/api/favourites": 60, "/api/profile": 30, "/api/forgot/start": 20,
          "/api/forgot/resend": 10, "/api/forgot/reset": 10}
MAX_BODY = 64 * 1024
HEADERS = [
    (b"content-security-policy", b"default-src 'self'; frame-ancestors 'none'; base-uri 'none'"),
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"no-referrer"),
    (b"strict-transport-security", b"max-age=31536000"),
]


class Guard:
    def __init__(self, app):
        self.app = app
        self.hits: dict[tuple[str, str], deque] = defaultdict(deque)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = dict(scope["headers"])
        length = headers.get(b"content-length")
        if length is not None:
            if not length.isdigit() or int(length) > MAX_BODY:
                return await JSONResponse({"error": "request too large"}, 413)(scope, receive, send)
        else:
            # No declared length (e.g. chunked upload): read the body here so the
            # limit cannot be bypassed, then replay it to the app.
            original_receive = receive
            chunks = bytearray()
            while True:
                message = await original_receive()
                if message["type"] != "http.request":
                    return
                chunks.extend(message.get("body", b""))
                if len(chunks) > MAX_BODY:
                    return await JSONResponse({"error": "request too large"}, 413)(scope, receive, send)
                if not message.get("more_body", False):
                    break
            body, replayed = bytes(chunks), False

            async def replay():
                nonlocal replayed
                if not replayed:
                    replayed = True
                    return {"type": "http.request", "body": body, "more_body": False}
                return await original_receive()

            receive = replay

        limit = LIMITS.get(scope["path"])
        if limit:
            # Behind a hosting proxy the real client is the last X-Forwarded-For entry.
            forwarded = headers.get(b"x-forwarded-for", b"").decode("latin-1")
            client = forwarded.split(",")[-1].strip() or (scope.get("client") or ["?"])[0]
            now, seen = time.monotonic(), self.hits[(scope["path"], client)]
            while seen and seen[0] < now - 60:
                seen.popleft()
            if len(seen) >= limit:
                return await JSONResponse({"error": "too many requests"}, 429)(scope, receive, send)
            seen.append(now)
            if len(self.hits) > 5000:  # bound memory used by stale client buckets
                for key in [k for k, v in self.hits.items() if not v or v[-1] < now - 60]:
                    if key != (scope["path"], client):
                        self.hits.pop(key, None)

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                message["headers"] = list(message.get("headers", [])) + HEADERS
            await send(message)

        await self.app(scope, receive, send_with_headers)
