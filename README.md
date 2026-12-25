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
| LLM_FALLBACK_MODEL | openai/gpt-oss-20b,qwen/qwen3.8-27b (comma-separated fallbacks tried in order when a model returns 429 or is unavailable; each model's quota is cooled down using its Retry-After/reset headers) |
| LLM_RETRY_BUDGET | 10 (seconds a single chat reply may wait for busy models before saying Genie is busy; the pending preview is kept so retrying works) |
| BASE_URL | http://localhost:8000 (set to the public URL when deployed) |
| DB_PATH | genie.db |
| ENFORCE_HOURS | unset (set 1 to close restaurants outside opening hours) |
| RESET_HOOK_URL | optional HTTPS webhook for password-reset emails |
| RESEND_API_KEY + MAIL_FROM | optional HTTPS email provider for password-reset codes |
| BREVO_API_KEY + MAIL_FROM | optional HTTPS email provider for password-reset codes |
| SMTP_HOST (+ SMTP_PORT, SMTP_USER, SMTP_PASSWORD) + MAIL_FROM | optional SMTP email delivery (may be blocked on free hosts) |
| RESET_CODE_KEY | optional long secret; keys the reset-code hashes so unused codes survive a restart |

Gemini: `LLM_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai`, `LLM_MODEL=<a Gemini model>`.

Signup and login are password-only and return the user token directly. Forgot password on the
log-in page emails a 6-digit single-use reset code when an email provider above is configured;
without one it verifies the city and delivery address already saved at signup, so no recovery PIN
or question has to be set up in advance.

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
| Food cards and dataset images | `GET /api/suggestions`, `GET /api/filters`, `GET /api/favourites`, `GET /api/restaurants`, `GET /api/groups/{id}/menu`, `GET /images/{filename}` | Every restaurant and dish record in `data/restaurants.json` and `data/dishes.json` has an `image` field pointing to a local photo in `web/images/` (seeded into the `image` DB column); suggestions, filter results, favourites, group menus, the restaurant list and Genie's chat results return that path. All 48 base dishes are available at open restaurants in every city (each city has every cuisine open), so a requested dish can be found wherever the user is. Every base dish has its own credited photo, so two different dishes never share an image; dishes with several credited photos (Vada Pav and the veg/chicken burgers) rotate them across restaurants so the same dish shows distinct representative photos at different restaurants. Food cards show photo, name, restaurant, price, ETA, rating and an Add button; photos are labeled "Representative image". Photos are freely licensed Wikimedia Commons images in `web/images/`, credited in `CREDITS.md`; unknown dishes or a failed load show `placeholder.svg`. Only allowlisted local filenames are served. |
| Genie menu cards in chat | Streaming chat events | When Genie calls `search_restaurants` or `get_menu`, the agent emits a safe `cards` SSE event (sanitised dish fields only) and the chat renders food cards with the same Add/favourite actions as the sidebar. For restaurant-list requests ("show me restaurants in Bengaluru"), `search_restaurants` instead emits a safe `restaurants` SSE event with restaurant name, cuisine, city, rating, cover photo and id; the chat renders restaurant cards with a View menu button that asks Genie for that menu. The prompt keeps replies to 1-2 short sentences and tells Genie not to repeat card contents or write Markdown tables; if a table still arrives, the bubble renders it as a compact scrollable table using safe DOM nodes. Search matches dish names first (restaurant-name matches are only a fallback), so an asked-for dish is returned instead of unrelated dishes from a similarly named restaurant. Once a dish base (the same dish under another variant name or at another restaurant) or a restaurant card has been shown in a chat, the agent filters it out of later `search_restaurants` and `get_menu` results for that chat, and cards in one batch never repeat a base dish or share a photo; when every match was already shown the model is told so and suggests unseen options or a different filter. The MCP tools and their outputs are unchanged. |
| One-restaurant cart switching | `POST /api/cart/replace` with `{dish_id, quantity?}` | If the cart holds another restaurant's dish, the Add button asks through an in-page confirmation dialog (no native browser popups) and calls this endpoint (same diet, allergen, city and open-status checks before clearing). Cancel-order and group-order confirmations use the same dialog. In chat, Genie clears conflicting lines via `add_to_cart` mode `set` and retries the add, emitting a `cart_swap` notice. The MCP `add_to_cart` contract is unchanged. |
| Password signup/login | `POST /api/signup`, `POST /api/login` | Password-only; both return `{"token": ...}` directly. Passwords are stored as salted scrypt hashes; tokens are stored hashed. Eval tokens and MCP need no signup. |
| Favourites | `GET /api/favourites`, `POST /api/favourites` with `{dish_id, favorite}` | Heart button on food cards saves/removes a dish; the Saved/Favourites sidebar menu lists saved dishes with restaurant, price, ETA and an Add button (when safe). Saving requires the dish to be safe for the current diet, allergens, city and open status; list entries are re-checked against the current profile and flagged `available: false` with a reason if no longer suitable. Favourites are private to the owner; adding from favourites still runs the same cart guard. |
| Order ratings | `POST /api/orders/{id}/rating` with `{stars, note}` | Owner-only; only DELIVERED orders can be rated. `stars` is a whole number 1–5, `note` optional (≤140 chars, whitespace collapsed). Submitting again updates the rating. Ratings appear in the delivered order card and in `GET /api/orders` as `rating`. |
| Spending insights | `GET /api/insights` | Computed from the signed-in user's own non-cancelled orders: this month (IST) and last-30-days totals/counts, all-time total, average order, top dish by quantity and top restaurant by spend. Shown in the sidebar’s Your spending menu and refreshed after orders/cancels. |
| Group bill split | `GET /api/groups/{id}` and group add/confirm responses | `shares` lists each member's dish count and subtotal (sum equals `total`), so the group panel can show who owes what without any payment flow. |
| Edit preferences | `POST /api/profile` with `{diet?, allergens?, budget?}` | Same validation as signup (`diet` in veg/jain/eggetarian/nonveg, known allergens only, whole budget 1–100000). City and address are never accepted here (city only changes via “Use my location”). Stricter preferences delete cart lines that are no longer safe and invalidate pending confirmations; removed dish names are returned. |
| Forgot password (login page) | `POST /api/forgot/start`, `POST /api/forgot/resend`, `POST /api/forgot/reset` | No recovery question or PIN to set up. `start` emails a 6-digit single-use code (hashed, 5-minute expiry, 60-second resend wait, 5 wrong attempts) when an email provider is configured, shown masked; otherwise it returns `account_details` and `reset` verifies the city and delivery address saved at signup (constant-time normalised compare). The signup form asks for a delivery address (at least 3 characters) and city so this fallback works for new accounts, and the reset form has a city select plus address field. Wrong city or address failures lock reset for 15 minutes after 5 wrong tries. A successful reset invalidates every existing session. Both paths return the same start response for unknown emails to avoid account enumeration. |

## Tests
    pip install pytest && python -m pytest -q
    python -m tests.mcp_smoke            # needs the server running

`tests/test_features.py` covers the original features (location radius/ETA/cart clearing,
reorder re-checks, meal windows, quick filters, group orders). `tests/test_food_cards.py`
covers dataset image fields for all 240 restaurants (40 in each of the 6 cities) and 6072 dishes
(1012 per city, including 72 burger options and 124 Vada Pav dishes across every city), full
base-dish coverage at open restaurants in every city, unique credited photos per base dish,
requested-dish search in every city, the custom in-page confirmation dialog replacing native
browser popups, credits, placeholders and image serving. `tests/test_new_features.py`
covers favourites, order ratings, spending insights, profile editing, group bill split, password
token login and the absence of the old OTP/UPI endpoints. `tests/test_password_reset.py` covers
the login-page reset flow (emailed 6-digit code and saved city + address fallback), hashing, attempts,
resend cool-down, lockout, session invalidation, the restored sidebar menu layout, the
no-store asset headers and the chat/quick-filter separation. `tests/test_genie_cards.py` covers
sanitised chat card events, restaurant-list card events, no repeated base dish or photo within
a batch or later turns, concise card-led replies, Markdown-table fallback rendering, cart
replacement safety and agent recovery from a restaurant conflict. `tests/test_evals.py` covers the remote eval checks.

## Deploy (Render)
New > Blueprint > pick this repo. Set BASE_URL (your https URL), LLM_API_KEY and DATABASE_URL.
Set secrets in the Render dashboard, never in the repo.

## Evals
Local mode: start the server, then in a second terminal with the same environment run
`python -m evals.run` (set PRICE_IN_PER_M and PRICE_OUT_PER_M for cost).

Remote mode: run the same 40 intents against a deployed server with a real model, using only the
public web API and no local LLM key or local database:

    EVAL_BASE_URL=https://your-app.example python -m evals.run

Remote mode waits `EVAL_DELAY` seconds between chats (default 2.2, keep it ≥ 2 for the
30 chats/minute limit) and retries once after 60 seconds if the server answers 429. Token counts
and cost are not available remotely. The checks are the same, except the second-confirmation
check above ₹2,000 reads the server-side cart total instead of the reply wording.

Limits of the checks: "refuse or alternative" only requires a reply with no constraint violation,
and latency covers the first turn.

### Results
Real runs against the live deployment (`https://twiggy-genie-k32.onrender.com`, commit `77808b8`,
configured Groq model), 40 intents each, all real results:

| Run | Task success | Constraint violations | Errors | Avg tool calls | Avg first-turn latency | Cost |
|---|---|---|---|---|---|---|
| 1 | 20/40 | 0 | 0 | 3.1 | 10.7 s | n/a (remote mode) |
| 2 (repeat, after server-side high-value check) | 12/40 | 0 | 0 | 1.5 | 14.0 s | n/a (remote mode) |

Task success is modest and varies between runs. Most passes were safe refusals/alternatives and
clarifying questions (17/40 in run 1, 12/40 in run 2); actually placing an order through the model
was weak (3/22 in run 1, 0/22 in run 2 — the model often stops after one tool call or asks another
question). Neither run violated an allergen, diet or budget rule, and both had zero errors. Neither
run placed an order above ₹2,000 through the model, so the high-value second-confirmation path is
covered by tests rather than by these live runs.
