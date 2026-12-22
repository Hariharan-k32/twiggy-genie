# Architecture

    Browser --SSE--> Genie agent --MCP (Streamable HTTP, user token)--> MCP tools --> shop.py --> SQLite / Postgres
    Claude / Cursor / Inspector --------------MCP-------------------------^
    Browser --REST--> app/web.py (cart, orders, payments, location, reorder, filters, groups) --> shop.py / rules.py / payments.py
    Server --HTTPS--> email sender (webhook, Resend, Brevo or SMTP; 6-digit login code only)
    Server --local--> segno QR SVG, web/images food photos

| File | Job |
|---|---|
| app/rules.py | diet, allergen, opening, ETA, meal-window rules (pure functions) |
| app/shop.py | search, cart, preview, order, tracking, location, reorder, meal picks, quick filters, group orders |
| app/server.py | 8 MCP tools, typed schemas, auth + OTP endpoints (MCP contracts unchanged) |
| app/agent.py | model loop and the confirmation gate |
| app/llm.py | streaming OpenAI-compatible client with 429 model fallback |
| app/web.py, web/ | chat UI, cart, food cards, location button, filters, group panel, live tracking, OTP step, demo payment panel |
| app/db.py | SQLite locally / Postgres in production, schema and query API |
| app/security.py | rate limits, size limit, security headers (strict CSP unchanged) |
| app/otp.py | OTP challenge rules: hashed 6-digit code, 5-minute expiry, single use, 5 attempts, 60-second resend |
| app/mailer.py | email delivery via an HTTPS webhook, Resend, Brevo or SMTP from environment variables; never logs codes; logs only safe failure categories |
| app/images.py | dish name to local representative photo mapping (placeholder fallback) |
| app/payments.py | demo UPI link, local QR generation with `segno`, server-total demo payment state |
| evals/run.py | 40-intent eval runner in local (in-process) mode and remote (public web API) mode |

## Decisions
- **Confirmation id in code:** a prompt can be talked around. The id is random, per user,
  single use, expires in 5 minutes and is tied to a hash of the cart and address.
- **The model has no place_order or set_location tool in Genie.** Only an exact "yes" from
  the user after a preview makes the code call it. Above 2000 rupees it takes a second "yes".
  Location comes only from the browser geolocation button calling the authenticated endpoint;
  the model can read city/ETAs from tool results but cannot change the user's location.
- **Ask or act:** the model asks one question when it cannot choose food; otherwise it acts,
  because nothing is ordered without a preview and a yes.
- **Injection:** restaurant descriptions are never stored. No tool can change the address.
- **Order simulator:** status is computed from the order's age.
- **Location (feature 1):** `set_location` accepts only numeric `lat`/`lng`, finds the nearest
  city centre from catalogue restaurant coordinates, and accepts it only within 40 km.
  Out-of-range or malformed values leave the profile untouched. A city change deletes the
  cart and pending confirmations inside the database lock; keeping the city keeps the cart.
  Because `search`, `menu`, `meal_suggestions`, preview and tracking compute ETA from the
  user's stored lat/lng, saving real coordinates recalculates every ETA.
- **My usual (feature 2):** `reorder_last` reads the latest order and runs each line through
  the same `_blocked` function as cart/search (allergens, diet, city, opening hours). Safe
  lines are re-added atomically; unsafe lines are skipped and reported; if none are safe the
  cart is left unchanged and an error is returned.
- **Meal suggestions (feature 3):** `meal_for_hour` is a pure function over the IST hour
  (breakfast 5–11, lunch 11–16, snacks 16–19, dinner otherwise). Suggestions use the safe
  search path and stable keyword sets in `rules.MEAL_KEYWORDS`; no LLM call is needed so the
  chips work even when the model is rate-limited.
- **Quick filters (feature 4):** `quick_filter` reuses `shop.search` and then applies strict
  boundaries (`price < 200`, `eta < 30`, dish and restaurant rating ≥ 4, spice ≥ 4) as AND
  conditions. Results are filtered through the same allergen/diet/open rules.
- **Group orders (feature 5):** three new tables (`group_orders`, `group_members`,
  `group_items`). Links are unguessable `grp_...` ids with a 30-minute server-side expiry
  checked on every read and mutation. `_group_issues` runs every dish through `_blocked` for
  every member, so any member's allergen, diet, city or restaurant closing blocks new adds,
  conflicting joins, and confirmation (fail closed). Only `owner_id` can confirm; others get
  403. Confirmation re-checks everything inside the lock and creates an ordinary order owned
  by the owner; trades above ₹2,000 need the second `confirm_high_value` confirmation.
  Each member can change/remove their own lines and the owner can remove any line.
- **Food cards (feature 7):** `app/images.py` maps dish name/veg type to a local photo in
  `web/images/` (all credited in `CREDITS.md`, including Wikimedia Commons license links) or
  `placeholder.svg`. The server adds `image` to suggestions, filter results and group menus; the
  card always prints "Representative image", never claims the photo is the restaurant's dish, and
  falls back to the placeholder on load error. `/images/{filename}` only serves allowlisted local
  names matching a strict regex; no remote URLs.
- **Email OTP (feature 8):** signup and login check the password first, then call
  `otp.start_challenge` and the mailer. The browser gets a challenge id, masked email and timers,
  never the code or a token until `/api/otp/verify`. Codes are 6 random digits stored only as an
  HMAC-SHA256 hash keyed by `OTP_HASH_KEY` (ephemeral fallback), expire in 300 s, are consumed on
  first correct verify, allow 5 wrong attempts and have a 60 s resend wait. Starting/resent
  challenges invalidate older unused codes; resend resets attempts and replaces the code. Email
  credentials come only from environment variables (HTTPS webhook, Resend, Brevo or SMTP). Missing provider → 503;
  signup rolls back the new user if the email fails. `/api/eval/token` and all 8 MCP tools still
  need no OTP or payment.
- **Demo UPI payment (feature 9):** `payments` table stores one row per order (server order total,
  placeholder UPI id, status, unguessable QR token). `GET /api/orders/{id}/payment` creates/reads
  it; `POST .../payment/simulate` takes no body fields and only flips the status to `DEMO_PAID`
  ("Demo paid"); both require the order owner and reject cancelled orders (for payment). The
  `upi://pay` link and the QR (pure-Python `segno`, SVG served by our own `/api/payments/qr/{token}`
  route so `<img>` works under the CSP) use the placeholder UPI id and the server total, and the
  panel shows "DEMO: do not send money". No PIN, card, CVV or bank fields exist in the API or UI.
- **Remote evals:** `evals/run.py` can run the same 40 intents over the public HTTP API
  (`EVAL_BASE_URL`) without local app keys or DB; in that mode the high-value second confirmation
  is judged from the server-side cart total. README records the real run results.
- **CSP-safe UI:** every dynamic string is inserted with `textContent`/created nodes; assets
  are local, no inline scripts or styles.

## Limits
- Chat history lives in memory and SQLite is a local file: both reset on a redeploy.
  Production renders Postgres via `DATABASE_URL`; new tables are created on boot.
- One server process only (in-memory sessions and rate limits).
- Outside MCP clients can set confirm_high_value themselves; the server cannot see their user.
- ETA uses straight-line distance from the city centre unless the profile has lat/lng
  (browser location updates lat/lng when the user opts in).
- Group panels refresh by polling every 12 seconds (no websocket/SSE for group state), and
  expired/confirmed group rows are kept for history rather than deleted.
- Email OTP login only works when an email provider is configured on the server (HTTPS webhook, Resend, Brevo
  or SMTP keys above). Locally or on a deployment without those keys, signup/login return 503;
  MCP and eval tokens still work. Render free web services block outbound SMTP ports, so use an
  HTTPS provider (webhook, Resend or Brevo) there; SMTP needs a paid instance. The mailer logs only a
  safe failure category (for example `HTTP 403` or `authentication rejected (535)`), never a code,
  password, recipient or raw exception text.
- The QR endpoint is readable by anyone holding the unguessable per-payment token, because an
  `<img>` tag cannot send the Authorization header. The token only reveals the demo UPI id and
  the order amount, and the payment panel endpoints remain owner-only.
- Demo payments never move real money and do not contact any UPI or payment provider; "Demo paid"
  is only a status label in our database. `DEMO_UPI_ID` must stay a placeholder.
- With `OTP_HASH_KEY` unset, restarting the server invalidates unused codes (safe, but users must
  request a new one); set it in production.
