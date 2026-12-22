# Twiggy Genie

Food ordering over MCP: commerce backend, MCP server at `/mcp`, and the Genie web agent.

## Run
    pip install -r requirements.txt
    export LLM_API_KEY=your_key          # never commit it
    python -m app.server                 # http://localhost:8000

| Variable | Default |
|---|---|
| LLM_BASE_URL | https://api.groq.com/openai/v1 |
| LLM_MODEL | openai/gpt-oss-120b (check your provider still offers it) |
| LLM_FALLBACK_MODEL | openai/gpt-oss-20b (used automatically when the primary model returns 429) |
| BASE_URL | http://localhost:8000 (set to the public URL when deployed) |
| DB_PATH | genie.db |
| ENFORCE_HOURS | unset (set 1 to close restaurants outside opening hours) |

Gemini: `LLM_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai`, `LLM_MODEL=<a Gemini model>`.

## Test token
    curl -X POST $BASE_URL/api/eval/token -H 'Content-Type: application/json' \
      -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'

In MCP Inspector choose Streamable HTTP, URL `$BASE_URL/mcp`, header `Authorization: Bearer <token>`.

## Web app features
All endpoints below require the normal user bearer token (except `/healthz`), live in
`app/web.py`, and call the same rule functions in `app/shop.py` as the MCP tools. The model
still has no tool to set location or place an order.

| Feature | Endpoint | Behaviour |
|---|---|---|
| Use my location | `POST /api/location` with `{lat, lng}` | Matches the browser coordinates to the nearest served city centre. If it is within 40 km, the user's city and lat/lng are updated and ETAs recalculate from the new coordinates. Changing city clears the cart and pending confirmations. If no served city is within 40 km, returns 400 and keeps the old city. Only `lat`/`lng` are read; address is never accepted. |
| My usual (reorder) | `POST /api/reorder` | Rebuilds the cart from the signed-in user's latest order. Each line is re-checked against current diet, allergens, city and restaurant open status; unsafe/closed/delisted lines are skipped and listed in `skipped`. If nothing is safe, returns 400 and leaves the cart untouched. |
| Time-of-day suggestions | `GET /api/suggestions` | Uses IST hour: 05–11 breakfast, 11–16 lunch, 16–19 snacks, otherwise dinner. Returns up to four diet/allergen-safe, open dishes plus a "surprise me" prompt and meal label. |
| Quick filters | `GET /api/filters?filter=budget&filter=fast` | Chips: `budget` (price < ₹200), `fast` (ETA < 30 min), `rated` (dish and restaurant rating ≥ 4), `spicy` (spice ≥ 4). Multiple chips combine with AND. Unknown or empty filters return 400. |
| Group orders | `POST /api/groups`, `GET /api/groups/{id}`, `POST /api/groups/{id}/join`, `POST /api/groups/{id}/items`, `GET /api/groups/{id}/menu`, `POST /api/groups/{id}/items/remove`, `POST /api/groups/{id}/confirm` | Owner starts a group at one open restaurant in their city; share link `/g/<group_id>` expires after 30 minutes. Friends join, add dishes from the group's restaurant, and adjust/remove their own lines. Every dish is checked against **every** member's diet, allergens, city and open status on join, add and confirm; joins that conflict with existing items are rejected. Only the owner can confirm (others get 403); above ₹2,000 the owner confirms a second time (`confirm_high_value: true`). Confirmation creates a real order for the owner. Expired links reject join/add/remove/confirm. |

## Tests
    pip install pytest && python -m pytest -q
    python -m tests.mcp_smoke            # needs the server running

`tests/test_features.py` covers each feature: location radius/ETA/cart clearing, reorder
re-checks, meal windows and safety, quick-filter boundaries, and group expiry, per-member
diet/allergen checks, owner-only confirmation and high-value confirmation.

## Deploy (Render)
New > Blueprint > pick this repo. Set BASE_URL (your https URL) and LLM_API_KEY.

## Evals
Start the server, then in a second terminal with the same environment: `python -m evals.run`
(set PRICE_IN_PER_M and PRICE_OUT_PER_M for cost).

Limits of the checks: "refuse or alternative" only requires a reply with no constraint violation,
and latency covers the first turn.

### Results
Not yet run with a real model. Paste the summary here.
