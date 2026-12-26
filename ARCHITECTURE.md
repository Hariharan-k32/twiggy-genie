# Architecture

    Browser --SSE--> Genie agent --MCP (Streamable HTTP, user token)--> MCP tools --> shop.py --> SQLite / Postgres
    Claude / Cursor / Inspector --------------MCP-------------------------^
    Browser --REST--> app/web.py (restaurants, menus, dish search, cart, orders, favourites, insights, profile, location, reorder, filters, groups) --> shop.py / rules.py
    Browser --chat/SSE--> Genie agent --MCP--> MCP tools --> shop.py --> SQLite / Postgres
    Server --local--> web/images food photos

| File | Job |
|---|---|
| app/rules.py | diet, allergen, opening, ETA, meal-window rules (pure functions) |
| app/shop.py | search and search diagnostics, browse restaurants/menus/search, cart, preview, order, tracking, location, reorder, meal picks, quick filters, favourites, ratings, insights, profile updates, group orders |
| app/server.py | 8 MCP tools, typed schemas, password signup/login endpoints (MCP contracts unchanged) |
| app/agent.py | model loop and the confirmation gate |
| app/llm.py | streaming OpenAI-compatible client with per-model 429 cooldowns, fallback chain and retry budget |
| app/web.py, web/ | browse food UI (city restaurants, menus, dish search) plus chat UI, cart, food cards, favourites, insights, profile editor, location button, filters, group panel with bill split, live tracking, order ratings |
| app/db.py | SQLite locally / Postgres in production, schema and query API |
| app/security.py | rate limits, size limit, security headers (strict CSP unchanged) |
| app/images.py | dataset dish/cuisine image paths to local representative photos (placeholder fallback) |
| evals/run.py | 40-intent eval runner in local (in-process) mode and remote (public web API) mode |

## Data model
SQLite locally, Postgres in production; `app/db.py` holds the schema and parameterised query
helpers. `data/restaurants.json` and `data/dishes.json` are the source catalogue, upserted on boot.

- `restaurants(id PK, name, city, cuisine, lat, lng, rating, open_hours, is_open, image)` — 240 rows
  (40 per city); `image` is the local cover path.
- `dishes(id PK, restaurant_id → restaurants.id, name, veg_type, jain_friendly, spice_level,
  allergens JSON, price, prep_minutes, rating, image)` — 6072 rows (1012 per city); `image` is the
  local dish photo. Catalogue rows are upserted by id on boot for both SQLite and Postgres.
- `users(id PK, email UNIQUE, password, diet, allergens JSON, city, budget, address, lat, lng)` —
  `password` is a salted scrypt hash; `city`/`lat`/`lng` change only through signup, profile reset
  fallback or the location endpoint.
- `tokens(token_hash PK, user_id, expires_at)` — SHA-256 hashes of random bearer tokens.
- `cart(user_id, dish_id, quantity, PK(user_id, dish_id))` — one restaurant per user's cart enforced
  by `app/shop.py`; `confirmations(id PK, user_id, cart_hash, total, expires_at, used)` stores
  single-use preview confirmations bound to the cart + address hash.
- `orders(id PK, user_id, restaurant_id, items JSON, total, created_at, cancelled)` — lifecycle
  status is derived from age by the simulator; `order_ratings(order_id PK, user_id, stars, note,
  created_at)` stores one owner-only rating for a delivered order.
- `favorites(user_id, dish_id, created_at, PK(user_id, dish_id))` — saved dishes, re-checked
  against the current profile on read.
- `group_orders(id PK, owner_id, restaurant_id, city, expires_at, status, order_id, created_at)`,
  `group_members(group_id, user_id, joined_at)`, `group_items(group_id, user_id, dish_id,
  quantity)` — shared group order links and per-member lines; bill shares are computed on read.
- `password_reset(id PK, user_id, email, code_hash, created_at, expires_at, resend_at, attempts,
  used)` and `password_reset_guard(user_id PK, failures, locked_until)` — keyed HMAC reset codes
  and lockouts.
- No table stores restaurant descriptions (prompt-injection text); they are dropped at seed time.
  There is no payment or admin table.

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
  search path, one per base dish, and stable keyword sets in `rules.MEAL_KEYWORDS`; no LLM call
  is needed so the chips work even when the model is rate-limited. A pure meal-word query
  (`breakfast`, `lunch`, `dinner`, `snacks`, optionally with "dish") passed to
  `search_restaurants` / `shop.search` matches those meal keywords, so "Surprise me with a
  breakfast dish under ₹1000" returns real breakfast dishes instead of nothing.
- **Quick filters (feature 4):** `quick_filter` reuses `shop.search` and then applies strict
  boundaries (`price < 200`, `eta < 30`, dish and restaurant rating ≥ 4, spice ≥ 4) as AND
  conditions, and shows each base dish at most once (at most 8 cards) so the same burger from
  five restaurants is not repeated. Results are filtered through the same allergen/diet/open rules.
- **Group orders (feature 5):** three new tables (`group_orders`, `group_members`,
  `group_items`). Links are unguessable `grp_...` ids with a 30-minute server-side expiry
  checked on every read and mutation. `_group_issues` runs every dish through `_blocked` for
  every member, so any member's allergen, diet, city or restaurant closing blocks new adds,
  conflicting joins, and confirmation (fail closed). Only `owner_id` can confirm; others get
  403. Confirmation re-checks everything inside the lock and creates an ordinary order owned
  by the owner; trades above ₹2,000 need the second `confirm_high_value` confirmation.
  Each member can change/remove their own lines and the owner can remove any line. `shares` in the
  group summary attributes each member's dish quantity and subtotal (sum equals `total`), so the
  bill split is derived from stored lines with no payment step.
- **Food cards and dataset images (feature 7):** every record in `data/restaurants.json`
  (240: 40 in each of the 6 cities) and `data/dishes.json` (6072: 1012 per city, including 72
  veg/chicken burger options and 124 Vada Pav dishes across every city) carries an `image` path
  pointing at a local photo in `web/images/`; the database schema and seed keep `image` columns
  (with an additive migration for existing SQLite/Postgres tables). Every city has at least one
  open restaurant in each of the 8 cuisines, and all 48 base dishes can be ordered at an open
  restaurant in every city: 17 name-affinity cuisine reassignments across the six cities give
  each city full cuisine coverage, every non-burger restaurant serves all base dishes of its
  cuisine as 25 unique-named variants, and the 36 burger restaurants add Veg Burger and Chicken
  Burger for 27 dishes. Each base dish maps to its own credited photo, so two different
  displayed dishes never share an image; dishes with several credited photos (Vada Pav at 30
  restaurants, plus the burgers) rotate those photos per restaurant so the same dish does not
  repeat one identical image everywhere. `app/images.py` validates explicit
  dataset paths and keeps a dish-name/cuisine fallback plus `placeholder.svg`, with all photos
  credited in `CREDITS.md` (Wikimedia Commons license links). The server adds `image` to
  suggestions, filter results, favourites, group menus and the restaurant list; MCP tool
  outputs stay unchanged and the agent looks up the dish photo when building chat cards. The
  card always prints "Representative image", never claims the photo is the restaurant's dish,
  and falls back to the placeholder on load error. `/images/{filename}` only serves allowlisted
  local names matching a strict regex; no remote URLs.
- **Favourites (feature 8):** a `favorites(user_id, dish_id)` table. Adding re-checks the dish
  through `_blocked` (only currently safe dishes can be saved); listing re-checks each saved dish
  against the current profile and reports `available` plus a reason, so stricter profile edits
  flag favourites instead of silently breaking them. Owner-scoped; adding from the Favourites
  sidebar menu goes through the normal cart guard.
- **Order ratings (feature 9):** `order_ratings(order_id, user_id, stars, note, created_at)`.
  `POST /api/orders/{id}/rating` uses `track_order` for ownership, requires `DELIVERED` (so
  cancelled or in-progress orders are rejected), validates whole stars 1–5 and collapses/limits
  the optional note to 140 chars. Re-rating updates the single row via SELECT + UPDATE/INSERT
  (Postgres-safe without extra SQL translation). `GET /api/orders` attaches `rating`; the
  `track_order` MCP output is unchanged.
- **Spending insights (feature 10):** `GET /api/insights` aggregates only the user's own
  non-cancelled orders: IST this-month and last-30-day totals, all-time total/count/average, top
  dish by quantity and top restaurant by spend. No LLM call; the sidebar refreshes after
  order and cancel events.
- **Editable profile (feature 11):** `POST /api/profile` accepts only `diet`, `allergens` and
  `budget` (same rules as signup); `city`, `address`, coordinates and email are rejected by an
  allowlist. Updates run inside the lock, delete any cart lines that became unsafe and clear
  pending confirmations, returning `removed_from_cart`. City changes remain exclusive to the
  browser geolocation endpoint.
- **Password-only auth:** signup and login return a normal bearer token directly. Demo UPI
  payments were removed along with their routes, tables and env variables; `/api/eval/token` and
  all 8 MCP tools need no account or payment.
- **Login-page password reset:** `password_reset(id, user_id, email, code_hash, created_at,
  expires_at, resend_at, attempts, used)` and `password_reset_guard(user_id, failures,
  locked_until)`. `POST /api/forgot/start` accepts an email; when an HTTPS email provider
  (`RESET_HOOK_URL`, Resend, Brevo or SMTP) is configured in `app/reset_email.py`, it sends a
  6-digit code and returns `method: "email_otp"` with a challenge id and masked address. Codes are
  stored only as keyed HMAC hashes, expire in 5 minutes, are single-use, allow 5 wrong attempts
  and resend after a 60-second cool-down (`POST /api/forgot/resend`). When no email provider is
  configured (or delivery fails), start returns `method: "account_details"` and
  `POST /api/forgot/reset` verifies the city and delivery address saved at signup (normalised,
  constant-time compare on both fields); 5 wrong attempts lock reset for 15 minutes. Unknown
  emails get the same start response as known ones. A successful reset re-hashes the new password
  and deletes all of the user's tokens so every old session is signed out. No recovery question
  or PIN is set up in advance.
- **Model rate limits:** `app/llm.py` tries the primary model then each comma-separated
  fallback model. A 429 records a per-model cooldown from `Retry-After` or the exhausted
  request/token reset headers, so a daily quota exhaustion skips straight to the next model
  instead of retrying the exhausted one; transient 429/5xx/timeouts retry within
  `LLM_RETRY_BUDGET` (10s), then raise `ModelBusy`. `app/web.py` turns `ModelBusy` into a
  short "Genie is a little busy" chat message (the generic "Something went wrong" is only
  for unexpected errors), including when the real MCP/anyio session wraps it in an
  `ExceptionGroup`; the route unwraps nested groups before deciding, and logs the traceback
  for genuine failures. `app/agent.py` rolls back a failed turn's user message,
  budget change and pending confirmation so the user can simply retry. Chat history sent to
  the model is capped (last 10 messages, 600 chars each) to keep requests small. The prompt
  also forbids offering anything outside the fixed diet/allergen profile and tells the model
  to search immediately instead of wasting calls on clarifying questions.
- **Genie menu cards and cart switching:** `app/agent.py` converts `search_restaurants` and
  `get_menu` results into a safe `cards` SSE event containing only display fields
  (id, name, price, restaurant, rating, spice, eta, veg type, local image path) and the chat
  renders them as normal food cards; raw tool rows are never sent to the browser. Restaurant-list
  requests (for example “show me restaurants in Bengaluru”, detected by `RESTAURANT_LIST` without
  hijacking dish questions that merely mention a restaurant) produce a separate safe
  `restaurants` SSE event (id, name, cuisine, city, rating, cuisine cover photo) rendered as
  restaurant cards with a View menu button; dish requests keep dish cards. When
  `add_to_cart` fails because the cart holds another restaurant's dishes, the agent clears the
  old lines with explicit `add_to_cart` mode `set` quantity 0 calls and retries the add,
  emitting a `cart_swap` notice; if clearing fails the original error stands. The web Add
  button asks through an in-page confirmation dialog (`confirmDialog` in `web/app.js`, also used
  for cancelling an order and placing group orders, including the second high-value group
  confirmation — there are no native browser popups) and calls `POST /api/cart/replace`, which
  runs the same `_blocked` safety checks before touching the old cart. The prompt tells Genie
  to keep replies to two short sentences, not to repeat card dishes/restaurants, and never to
  write Markdown tables; `renderRich` in `web/app.js` still parses any Markdown table into a
  small scrollable DOM table instead of showing raw pipes. Shown dish ids, normalized base dish
  names and restaurant card ids are tracked per chat session in `app/agent.py`: each
  `search_restaurants` call over-fetches up to 50 candidates, tool results are filtered to
  unseen base dishes, and a batch or later turn never shows two cards for the same base dish
  (the same dish under another variant name or at another restaurant) or shares one image path
  (at most 6 cards per search and 8 per menu); only cards actually emitted are marked shown.
  `shop.search` ranks dish-name matches above restaurant-name-only fallback matches and returns
  at most three dishes per restaurant from distinct base dishes, so the asked-for dish surfaces.
  It first folds common spelling variants (`biriyani` → `biryani`, `muttin` → `mutton`,
  `panner` → `paneer`, `chilly` → `chilli`, `parota` → `paratha`) and then allows a small
  per-word edit distance (one edit, or two on words of eight or more letters), so typing slips
  still find the real dish while a genuinely different dish name (for example `chettinad
  biriyani`) returns no match. Diet, allergen and city filters run before matching, so fuzzy
  search can never surface a blocked dish.
  When every matching item was already shown, the filtered tool result returns
  `already_shown: true` with a note so the model suggests another dish, cuisine, budget or
  filter instead of repeating cards. When only part of a restaurant's menu was shown before,
  the filtered `get_menu` result includes `omitted_already_shown` and a note that those dishes
  are still on the menu (so the model never calls them missing). An empty search gets a note
  explaining that nothing matched for the profile and filters, and that budget should only be
  blamed when `max_price` was actually passed. The agent enriches that note with
  `shop.explain_search`, which reports the concrete reason (for example "Veg Dum Biryani matches
  but is skipped for your profile: contains your allergen: tree nut", or the cheapest price over
  `max_price`) and lists up to four profile-safe alternatives; the prompt then requires the
  model to state that reason, never offer the blocked dish and only offer dishes from that
  note or a later safe search, and forbids invented dish names, restaurant IDs and passing the
  profile budget as `max_price` unless the user asked for a price limit. Restaurant-list requests
  (including misspellings like "how many restuarants in chennai") return a fresh batch of
  restaurant cards plus `matched_restaurant_count` for the total number of matching open
  restaurants. A pure list request with no dish or cuisine words ("show restaurants in Chennai",
  "how many restaurants in Chennai", "show menu cards") is prefetched in code through the same
  `search_restaurants` MCP tool before the model is called, so the restaurant cards (and the
  matching tool event) appear even if the model forgets to call the tool; a redundant model call
  for the same list reuses that result instead of showing a second batch. Any dish or cuisine
  word in the request ("biryani restaurants in Chennai") keeps the normal model-driven search.
  No MCP tool schema or output changes.
- **Deterministic browse view (no model in the core path):** the left side of the app has two
  tabs. **🍽️ Browse food** is the default and is a normal food-ordering view built with DOM nodes
  only (`web/app.js`): it loads `GET /api/restaurants` for the profile's city, shows every open
  restaurant with its local cover photo, cuisine, rating and `safe_dish_count`, opens
  `GET /api/restaurants/{restaurant_id}/menu` (safe dishes only, with `hidden_for_safety`), and
  runs `GET /api/search?q=` for a typed dish or restaurant. `shop.browse_menu` and
  `shop.browse_search` reuse `_blocked`, `search` and `_view`, so the browse UI can never show a
  dish that MCP would hide for diet, allergen, city or closed status. Adding from a browse card
  uses the existing cart endpoint and conflict dialog; checkout still runs in chat through the
  preview and confirmation gate, so the order-safety contract is unchanged. When a browse
  search is empty, `shop.explain_search` explains why and returns safe alternatives, which the
  UI renders under the explanation. **🧞 Ask Genie** keeps the conversational agent as before.
  Trade-off: browse results are capped (24 dishes) and not personalised beyond the profile
  rules, and the browse UI intentionally has no "place order" button, so a user who wants to
  check out switches to chat (or the review button does it automatically).
- **Premium local-only design:** the login hero and app shell use a warm editorial design system
  (serif display headings, glass surfaces, local gradients and shadows) with light/dark themes,
  responsive layouts and a six-city showcase, all from `web/style.css` with no external assets,
  inline styles or inline scripts.
- **Chat layout and app-style sidebar menu:** the left column (`.main-col`) holds the
  Browse/Ask Genie tabs; the browse card is shown by default and the chat card is hidden until
  the user opens it. The chat card contains only the header,
  scrollable messages, composer and footer, so it fills the viewport height without being
  squeezed. To its right is an app-style account/profile header plus a card of collapsible
  `<details>` menu rows (cart, orders, favourites, group order, quick filters & picks, spending,
  location). Clicking a row opens it like a mobile app menu and closes the others; quick filters
  and suggested food cards live inside their own row and add their results to the chat. The
  group deep link `/g/<id>` opens the Group order row directly.
- **Fresh app assets:** `/`, `/app.js`, `/style.css` and `/g/<id>` are served with
  `Cache-Control: no-store`, and the HTML links carry a version query, so a deploy can never
  pair a stale cached script with new markup (which previously broke buttons and reset).
- **Remote evals:** `evals/run.py` can run the same 40 intents over the public HTTP API
  (`EVAL_BASE_URL`) without local app keys or DB; in that mode the high-value second confirmation
  is judged from the server-side cart total. README records the real run results.
- **CSP-safe UI:** every dynamic string is inserted with `textContent`/created nodes; assets
  are local, no inline scripts or styles.

## Trade-offs
- **Code-owned confirmation gate over model autonomy:** the model cannot call `place_order`;
  only the preview + explicit "yes" path in `app/agent.py` can. This lowers one-shot ordering
  success in evals (the model sometimes stops or over-asks) but guarantees a preview and second
  confirmation above ₹2,000, and keeps safety independent of model behaviour.
- **Linear rule-filtered catalogue scan over a search index:** with 6072 dishes a per-city query
  is fast and always applies current diet/allergen/open-hour rules, at the cost of not scaling
  to huge catalogues without an index.
- **Strict local assets over a CDN:** all photos and CSS/JS are local with a strict CSP and no
  external requests, which is privacy-friendly and reliable on free hosting, but makes the repo
  about 10 MB and photos are representative Wikimedia images rather than exact restaurant shots.
- **Base-dish card dedupe over showing every variant:** cards never repeat a base dish or photo
  (same dish at another restaurant or another variant name), which keeps chats varied but means
  a long menu takes several turns/restaurants to show every base; the model receives explicit
  `already_shown` and omission notes so it offers unseen options.
- **Single process with in-memory sessions and rate limits:** simple and works on one free Render
  instance; chat sessions reset on redeploy/restart and the app is not horizontally scalable as
  written. Group bill state uses 12-second polling while chat and order tracking use SSE.
- **Free Groq model with fallback chain over a paid model:** zero inference cost and resilience
  to per-model 429s, at the cost of rate limits and modest tool-calling accuracy as reported in
  the honest README eval results.
- **Password-only accounts with optional email provider:** no OTP/PIN setup friction; the reset
  fallback relies on the saved city + address when no email provider is configured, which is
  weaker than email verification but avoids secrets/cost on the free tier.
- **One shared SQL schema across SQLite and Postgres:** local setup needs no database server,
  but dialect differences are handled manually (additive column migrations, explicit
  SELECT-then-INSERT/UPDATE instead of `ON CONFLICT`).

## Limits
- Chat history lives in memory and SQLite is a local file: both reset on a redeploy.
  Production renders Postgres via `DATABASE_URL`; new tables are created on boot.
- One server process only (in-memory sessions and rate limits).
- Outside MCP clients can set confirm_high_value themselves; the server cannot see their user.
- ETA uses straight-line distance from the city centre unless the profile has lat/lng
  (browser location updates lat/lng when the user opts in).
- Group panels refresh by polling every 12 seconds (no websocket/SSE for group state), and
  expired/confirmed group rows are kept for history rather than deleted.
- Password-only accounts have no email verification or logout-everywhere button; passwords are
  stored as salted scrypt hashes and tokens are stored hashed. Password reset emails a 6-digit
  code only when an email provider is configured; otherwise it relies on the city and delivery
  address saved at signup (the signup UI requires an address of at least 3 characters and always
  has a city; older accounts with no saved address cannot use that fallback). `RESET_CODE_KEY`
  should be set in production so unused code hashes survive restarts (the built-in ephemeral
  key only invalidates them).
- Favourites are stored as dish ids only; they never place orders or reserve stock. Bill split
  shares are informational and no payment is collected anywhere in the app.
