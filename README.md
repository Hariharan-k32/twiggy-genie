# Twiggy Genie

Food ordering over MCP: commerce backend, MCP server at `/mcp`, and the Genie web agent.

- **Live app:** https://twiggy-genie-k32.onrender.com
- **Repo:** https://github.com/Hariharan-k32/twiggy-genie

## Run
    pip install -r requirements.txt
    export LLM_API_KEY=your_key          # never commit it
    python -m app.server                 # http://localhost:8000

`.env.example` lists every supported variable with placeholders (`cp .env.example .env` for
reference; the app reads process environment variables, so export them or set them in the Render
dashboard). Never put real secrets in `.env.example`, `.env.local`, `.neon` or git.

| Variable | Default |
|---|---|
| LLM_BASE_URL | https://api.groq.com/openai/v1 |
| LLM_MODEL | openai/gpt-oss-120b (check your provider still offers it) |
| LLM_FALLBACK_MODEL | openai/gpt-oss-20b,qwen/qwen3.8-27b (comma-separated fallbacks tried in order when a model returns 429 or is unavailable; each model's quota is cooled down using its Retry-After/reset headers) |
| LLM_RETRY_BUDGET | 10 (seconds a single chat reply may wait for busy models before saying Genie is busy; the pending preview is kept so retrying works) |
| BASE_URL | http://localhost:8000 (set to the public URL when deployed) |
| DATABASE_URL | unset (SQLite locally; set a Postgres URL such as Neon in production) |
| DB_PATH | genie.db (used when DATABASE_URL is unset) |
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

## Keep the live link awake (through 31 Jan 2027, no manual action)

`render.yaml` runs the app on Render's free plan, which sleeps the instance after about 15
minutes without traffic; the first visit afterwards can show a 502 for 20-60 seconds while it
boots. `.github/workflows/keep-alive.yml` runs on GitHub Actions (free for public repositories)
and pings `https://twiggy-genie-k32.onrender.com/healthz` every 3 minutes. Each run stays alive
for about 5h45m; after ~5h15m it queues its own successor with the GitHub API (`workflow_dispatch`
using the workflow's `actions: write` token), and the `keep-alive` concurrency group makes the
successor cancel the old run and take over immediately. The 30-minute `schedule` is only an extra
safety net, so delayed or skipped cron ticks cannot leave the app unwatched. It keeps renewing
itself day and night with no manual action for as long as the repository stays public and
Actions stays enabled. You can also start a run by hand from the repository's **Actions** tab
(`Keep alive` -> `Run workflow`). To stop keeping the instance warm later, delete the workflow
file or disable the workflow in the Actions tab and the free instance sleeps again after ~15
minutes. If Actions is ever unavailable, a free uptime monitor such as UptimeRobot checking the
same `/healthz` URL every 5 minutes works too; upgrading the Render service off the free plan
removes sleeping entirely. Note Render's free plan includes 750 instance-hours per month per
workspace: one always-on service uses 744 hours in a 31-day month, so keep this Render workspace
to this single free service through January.

## Get found on search engines (free)

The app ships everything a crawler needs without a paid SEO service:

- `GET /robots.txt` (allows the storefront, blocks `/api/`, `/mcp` and `/g/`, points to the sitemap)
- `GET /sitemap.xml` (absolute URLs built from `BASE_URL` / `RENDER_EXTERNAL_URL`)
- Canonical `Link` response header and `<link rel="canonical">` on the HTML
- Title, meta description/keywords, Open Graph and Twitter cards
- JSON-LD (`WebSite`, `Organization`, `WebApplication`) injected by `app.js` at runtime, so the HTML
  stays free of external URLs and inline scripts under the strict CSP
- `GET /site.webmanifest` and a `<noscript>` description of the service
- IndexNow ownership key at `/<key>.txt` (the key is public, not a secret)

After a deploy, tell search engines about the site once:

1. Google Search Console (`https://search.google.com/search-console`): add the URL-prefix property
   `https://twiggy-genie-k32.onrender.com/`, verify it with the HTML tag or DNS record (needs your
   own Google account), then submit `https://twiggy-genie-k32.onrender.com/sitemap.xml`.
2. Bing Webmaster Tools (`https://www.bing.com/webmasters`): import from Search Console or verify
   the site; Bing also feeds DuckDuckGo and other partners. Submitting `sitemap.xml` is optional.
3. The IndexNow key is served for Bing/Yandex-style instant indexing. The HTML is static, so ping
   the homepage after a notable content change:

       curl -X POST https://api.indexnow.org/indexnow -H 'Content-Type: application/json' \
         -d '{"host":"twiggy-genie-k32.onrender.com","key":"9f3b7c2e5a1d4e6f8b0c2d4e6f8a1b3c","urlList":["https://twiggy-genie-k32.onrender.com/"]}'

Sitemap submission is a one-time free step that needs access to the owner's Google/Bing account;
nothing else needs a paid plan.

## Test token
    curl -X POST $BASE_URL/api/eval/token -H 'Content-Type: application/json' \
      -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'

In MCP Inspector choose Streamable HTTP, URL `$BASE_URL/mcp`, header `Authorization: Bearer <token>`.

## Test logins
Sign in on the live web app (`https://twiggy-genie-k32.onrender.com`) with either pre-created demo
account (these are test accounts, not secrets):

| Email | Password | Profile |
|---|---|---|
| `demo@twiggy.dev` | `TwiggyDemo123!` | non-veg, tree-nut allergen, Chennai, budget ₹500 |
| `veg@twiggy.dev` | `TwiggyVeg123!` | veg, peanut allergen, Bengaluru, budget ₹400 |

You can also sign up any new email + 8-character password in the app. For automated MCP tests use
`POST /api/eval/token` above — it creates a fresh user for that profile and needs no account.

## Required contract
- `POST /api/eval/token` with `{diet, allergens, city, budget}` creates a fresh user and returns
  `{"token": "..."}`, usable as the MCP bearer token.
- `POST /mcp` (Streamable HTTP) requires `Authorization: Bearer <token>` and serves exactly
  `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`,
  `track_order` and `cancel_order` with typed schemas and the same outputs as the dataset brief.

## Feature status
| Requirement | Status | Evidence |
|---|---|---|
| M1 Auth and profile | Done | `POST /api/signup`, `POST /api/login`, salted scrypt password hashes, hashed bearer tokens, per-user profile (address, city, diet, allergens, budget) and editable preferences. Tests: `test_new_features.py`, `test_password_reset.py`, `test_security.py`. |
| M2 Commerce API | Done | Search filters (cuisine, veg, price, rating, ETA, spice), menus, one-restaurant cart, preview/place/cancel, time-based order lifecycle simulator, closed-restaurant and city checks. Tests: `test_features.py`, `test_guardrails.py`. |
| M3 MCP server | Done | `/mcp` Streamable HTTP with per-user bearer auth and exactly the 8 required typed tools (`search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`). `place_order` needs a single-use, expiring confirmation id from `preview_order`. Real client check: `python -m tests.mcp_smoke`. |
| M4 Genie agent | Done | Uses the same 8 MCP tools over Streamable HTTP (but cannot call `place_order`; only the code confirmation gate can), multi-turn edits/quantity changes, one clarifying question when vague, streaming replies + tool trace, preview + "yes" before ordering. Tests: `test_genie_cards.py`, `test_guardrails.py`. |
| M5 Guardrails in code | Done | `_blocked` enforces diet/allergen/city/open status on search, add, replace, reorder, group add and confirm; confirmation id hash/expiry/single-use; second confirmation above ₹2,000; restaurant descriptions are never sent to the model; prompt injection in menu data is ignored. Tests: `test_guardrails.py`, `test_security.py`, `test_features.py`. |
| M6 Evals | Done | `evals/run.py` runs 40 sample intents in local or remote mode and reports task success, constraint violations, avg tool calls, latency and cost. Honest live results: 20/40 then 12/40, 0 constraint violations, 0 errors (see Results below). |
| G1 Streaming replies + trace | Done | SSE `POST /api/chat` streams `text`, `tool`, `cards`/`restaurants`, `cart`, `order` events rendered in the chat UI. |
| G2 Preference memory | Done | `POST /api/reorder` ("My usual") rebuilds the latest order with fresh safety checks; the agent prompt receives recent past-order dish names. |
| G3 Live order tracking | Done | `track_order` MCP tool and `GET /api/orders/{id}/events` SSE stream drive live status updates in the order panel. |
| Browse food without the model | Done | The default **🍽️ Browse food** tab lists every open restaurant in the user's city with how many dishes fit their diet and allergens, opens any menu, and searches dishes through deterministic endpoints (`GET /api/restaurants`, `GET /api/restaurants/{restaurant_id}/menu`, `GET /api/search?q=`) that apply the same `_blocked` rules as MCP. It never calls the LLM, so listing, browsing and finding a requested dish work even while the model is busy or out of quota. Add buttons use the same cart and the order is still confirmed in chat. Tests: `test_browse_app.py`. |
| Safe empty-search explanations | Done | When a dish search matches nothing, `explain_search` says why (allergen, diet, price or filters) and offers only profile-safe alternatives; the Genie tool note now carries that reason plus those alternatives, and the prompt forbids inventing dish names/IDs, offering blocked dishes, or passing the profile budget as `max_price` unless the user asked for a price limit. Tests: `test_browse_app.py`, `test_genie_cards.py`. |
| Bonus | Done | Group orders with shared link + bill split (confirm gate in code), time-of-day suggestions, quick filters, favourites, order ratings, spending insights, profile editing. Hinglish/English replies are supported in the prompt; voice ordering is not implemented. |
| Older transcripts | Fixed | Quick filters show each base dish once, meal words work in search, "how many restaurants" returns the city count, already-shown cards are described as shown earlier (never "not on the menu"), and dish search tolerates spelling slips such as `biriyani`, `muttin`, `panner`, `chilly` and `parota`. Empty searches explain the real allergen/diet/price reason instead of calling a dish unavailable, and the browse tab handles restaurants, menus and requested dishes without relying on the model. Tests: `test_features.py`, `test_genie_cards.py`, `test_browse_app.py`. |

## Web app features
All endpoints below require the normal user bearer token (except `/healthz`), live in
`app/web.py`, and call the same rule functions in `app/shop.py` as the MCP tools. The model
still has no tool to set location or place an order.

| Feature | Endpoint | Behaviour |
|---|---|---|
| Browse restaurants & menus (no model) | `GET /api/restaurants`, `GET /api/restaurants/{restaurant_id}/menu` | The web app opens on the **🍽️ Browse food** tab (the **🧞 Ask Genie** tab holds the chat). Restaurants returns `{restaurants, city, count}` for every open restaurant in the user's city, including a local cover photo and `safe_dish_count` (how many dishes fit the signed-in profile); restaurants with no safe dishes are still listed and say so honestly. The menu endpoint returns one restaurant's open, profile-safe dishes (same `_blocked` checks as MCP) plus `hidden_for_safety`; it returns 400 for an unknown or closed restaurant. Food cards support Add, favourite and cart replacement through the existing dialog, and checkout stays in chat with the confirmation gate. |
| Browse dish search (no model) | `GET /api/search?q=` | Case- and typo-tolerant dish search across every open restaurant in the user's city. Returns `{query, city, dishes}` with local images, prices, ETA and restaurant name; if nothing matches, `advice` carries a plain-language reason (allergen, diet, price limit or filters) and up to four checked safe alternatives — a blocked dish is never returned as a dish or alternative. Empty `q` returns no dishes. This is the same search engine as `shop.search` and never needs an LLM turn. |
| Use my location | `POST /api/location` with `{lat, lng}` | Matches the browser coordinates to the nearest served city centre. If it is within 40 km, the user's city and lat/lng are updated and ETAs recalculate from the new coordinates. Changing city clears the cart and pending confirmations. If no served city is within 40 km, returns 400 and keeps the old city. Only `lat`/`lng` are read; address is never accepted. |
| My usual (reorder) | `POST /api/reorder` | Rebuilds the cart from the signed-in user's latest order. Each line is re-checked against current diet, allergens, city and restaurant open status; unsafe/closed/delisted lines are skipped and listed in `skipped`. If nothing is safe, returns 400 and leaves the cart untouched. |
| Time-of-day suggestions | `GET /api/suggestions` | Uses IST hour: 05–11 breakfast, 11–16 lunch, 16–19 snacks, otherwise dinner. Returns up to four diet/allergen-safe, open dishes (one per base dish) plus a "surprise me" prompt and meal label. Meal words like `breakfast`, `lunch`, `dinner` or `snacks` also work as `search_restaurants` queries. |
| Quick filters | `GET /api/filters?filter=budget&filter=fast` | Chips: `budget` (price < ₹200), `fast` (ETA < 30 min), `rated` (dish and restaurant rating ≥ 4), `spicy` (spice ≥ 4). Multiple chips combine with AND; results show at most one card per base dish (so Veg Burger is not repeated for five restaurants). Unknown or empty filters return 400. |
| Group orders | `POST /api/groups`, `GET /api/groups/{id}`, `POST /api/groups/{id}/join`, `POST /api/groups/{id}/items`, `GET /api/groups/{id}/menu`, `POST /api/groups/{id}/items/remove`, `POST /api/groups/{id}/confirm` | Owner starts a group at one open restaurant in their city; share link `/g/<group_id>` expires after 30 minutes. Friends join, add dishes from the group's restaurant, and adjust/remove their own lines. Every dish is checked against **every** member's diet, allergens, city and open status on join, add and confirm; joins that conflict with existing items are rejected. Only the owner can confirm (others get 403); above ₹2,000 the owner confirms a second time (`confirm_high_value: true`). Confirmation creates a real order for the owner. Expired links reject join/add/remove/confirm. |
| Food cards and dataset images | `GET /api/suggestions`, `GET /api/filters`, `GET /api/favourites`, `GET /api/restaurants`, `GET /api/groups/{id}/menu`, `GET /images/{filename}` | Every restaurant and dish record in `data/restaurants.json` and `data/dishes.json` has an `image` field pointing to a local photo in `web/images/` (seeded into the `image` DB column); suggestions, filter results, favourites, group menus, the restaurant list and Genie's chat results return that path. All 48 base dishes are available at open restaurants in every city (each city has every cuisine open), so a requested dish can be found wherever the user is. Every base dish has its own credited photo, so two different dishes never share an image; dishes with several credited photos (Vada Pav and the veg/chicken burgers) rotate them across restaurants so the same dish shows distinct representative photos at different restaurants. Food cards show photo, name, restaurant, price, ETA, rating and an Add button; photos are labeled "Representative image". Photos are freely licensed Wikimedia Commons images in `web/images/`, credited in `CREDITS.md`; unknown dishes or a failed load show `placeholder.svg`. Only allowlisted local filenames are served. |
| Genie menu cards in chat | Streaming chat events | When Genie calls `search_restaurants` or `get_menu`, the agent emits a safe `cards` SSE event (sanitised dish fields only) and the chat renders food cards with the same Add/favourite actions as the sidebar. For restaurant-list requests ("show me restaurants in Bengaluru"), `search_restaurants` instead emits a safe `restaurants` SSE event with restaurant name, cuisine, city, rating, cover photo and id; the chat renders restaurant cards with a View menu button which opens that menu in the browse view (and the chat can still describe the menu). Pure list requests with no dish or cuisine words ("show restaurants in Chennai", "how many restaurants in Chennai", "show menu cards") are prefetched in code through the same `search_restaurants` MCP tool before the model runs, so the cards appear even when the model forgets to call the tool; a redundant model call for the same list reuses that result instead of double-showing, and a request with a dish or cuisine word ("biryani restaurants in Chennai") stays model-driven. The prompt keeps replies to 1-2 short sentences and tells Genie not to repeat card contents or write Markdown tables; if a table still arrives, the bubble renders it as a compact scrollable table using safe DOM nodes. Search matches dish names first (restaurant-name matches are only a fallback), so an asked-for dish is returned instead of unrelated dishes from a similarly named restaurant. Once a dish base (the same dish under another variant name or at another restaurant) or a restaurant card has been shown in a chat, the agent filters it out of later `search_restaurants` and `get_menu` results for that chat, and cards in one batch never repeat a base dish or share a photo; when every match was already shown the model is told so and suggests unseen options or a different filter. The MCP tools and their outputs are unchanged. |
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
reorder re-checks, meal windows and meal-word search, quick filters with no repeated base dish,
group orders). `tests/test_food_cards.py`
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
a batch or later turns, meal-word searches, "how many restaurants" count handling, concise
card-led replies, Markdown-table fallback rendering, cart replacement safety and agent recovery
from a restaurant conflict. `tests/test_browse_app.py` covers the browse restaurants/menu/search
endpoints, profile-safe alternatives and hidden-dish counts, the concrete empty-search note
(allergen, price and safe alternatives), prompt guardrails against invented dishes/IDs and the
DOM-only browse UI wiring. `tests/test_evals.py` covers the remote eval checks.

## AI usage log
- An AI coding assistant (OpenCode with a DeepSeek model) was used for pair programming: code
  edits, test writing, image-credit lookups for Wikimedia Commons photos, data-catalogue
  regeneration and documentation updates. Every change was checked with `pytest` (the full suite),
  `node --check web/app.js`, live HTTP/MCP checks against the Render deployment, and manual review
  of diffs; no AI-generated code was committed without a passing test run or live verification.
- The shipped Genie chat agent itself uses an external LLM through an OpenAI-compatible API
  (Groq `openai/gpt-oss-120b` with `openai/gpt-oss-20b` and `qwen/qwen3.8-27b` fallbacks, all
  configurable). Model output is never trusted for safety: diet/allergen/price/order gates live in
  Python code (`app/shop.py`, `app/rules.py`, `app/agent.py`).
- MCP tool schemas and the model prompt are written by hand; the 40-intent eval suite measures
  the model's task success honestly, including low-scoring runs, in the Results section above.
- No user secrets, API keys or session data were sent to AI coding assistants; keys stay in
  Render environment variables / local ignored env files.

## Deploy (Render)
New > Blueprint > pick this repo. Set BASE_URL (your https URL), LLM_API_KEY and DATABASE_URL.
Set secrets in the Render dashboard, never in the repo. `.env.example` documents every variable.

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
