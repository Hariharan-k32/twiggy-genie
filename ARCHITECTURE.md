# Architecture

    Browser --SSE--> Genie agent --MCP (Streamable HTTP, user token)--> MCP tools --> shop.py --> SQLite / Postgres
    Claude / Cursor / Inspector --------------MCP-------------------------^
    Browser --REST--> app/web.py (cart, orders, location, reorder, filters, groups) --> shop.py / rules.py

| File | Job |
|---|---|
| app/rules.py | diet, allergen, opening, ETA, meal-window rules (pure functions) |
| app/shop.py | search, cart, preview, order, tracking, location, reorder, meal picks, quick filters, group orders |
| app/server.py | 8 MCP tools, typed schemas, auth endpoints (contracts unchanged) |
| app/agent.py | model loop and the confirmation gate |
| app/llm.py | streaming OpenAI-compatible client with 429 model fallback |
| app/web.py, web/ | chat UI, cart, location button, filters, group panel, live tracking |
| app/db.py | SQLite locally / Postgres in production, schema and query API |
| app/security.py | rate limits, size limit, security headers |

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
