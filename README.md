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
| OTP_HASH_KEY | unset (an ephemeral per-process key is used; unused login codes then stop working after a restart) |
| MAIL_FROM | unset (sender for login codes, e.g. `Twiggy Genie <login@example.com>`) |
| EMAIL_WEBHOOK_URL | unset (HTTPS sender: a web app that accepts `{token, to, subject, text}` and answers `{ok: true}`; works on Render free) |
| EMAIL_WEBHOOK_TOKEN | unset (shared secret sent to `EMAIL_WEBHOOK_URL`) |
| RESEND_API_KEY | unset (Resend HTTPS email provider for login codes; needs `MAIL_FROM`) |
| RESEND_API_URL | https://api.resend.com/emails |
| BREVO_API_KEY | unset (Brevo HTTPS email provider for login codes; needs `MAIL_FROM`) |
| BREVO_API_URL | https://api.brevo.com/v3/smtp/email |
| SMTP_HOST / SMTP_PORT / SMTP_USER / SMTP_PASSWORD | unset / 587 / unset / unset (SMTP provider; needs `MAIL_FROM`; free Render services block SMTP ports) |
| DEMO_UPI_ID | demo.twiggy@upi (placeholder payee for the demo payment QR; invalid values fall back to the default) |

Gemini: `LLM_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai`, `LLM_MODEL=<a Gemini model>`.

Email login needs one provider configured with its keys from the environment:
`EMAIL_WEBHOOK_URL` (+ optional `EMAIL_WEBHOOK_TOKEN`), `RESEND_API_KEY` + `MAIL_FROM`,
`BREVO_API_KEY` + `MAIL_FROM`, or `SMTP_HOST` (+ optional `SMTP_PORT`, `SMTP_USER`,
`SMTP_PASSWORD`) + `MAIL_FROM`. Without one, signup and login return 503
("email verification is not configured on this server"). Codes are never logged or returned by
the API.

**Render free web services block outbound SMTP ports 25, 465 and 587**, so Gmail SMTP cannot
work on the free plan (the log shows `email delivery failed (smtp): OSError`). Use an HTTPS
sender there. `EMAIL_WEBHOOK_URL` is the simplest: deploy a Google Apps Script web app that
calls `MailApp.sendEmail` and answers `{ok: true}` — it sends from your own Gmail account with
no third-party signup and no domain to verify. SMTP works only on a paid Render instance.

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
| Food cards | `GET /api/suggestions`, `GET /api/filters`, `GET /api/groups/{id}/menu`, `GET /images/{filename}` | Suggestions, filter results and group menus include a local `image` path. Food cards show photo, name, restaurant, price, ETA, rating and an Add button; photos are labeled “Representative image”. Photos are freely licensed Wikimedia Commons images in `web/images/`, credited in `CREDITS.md`; dishes without a match or with a failed load show `placeholder.svg`. Only allowlisted local filenames are served. |
| Email OTP signup/login | `POST /api/signup`, `POST /api/login`, `POST /api/otp/verify`, `POST /api/otp/resend` | Signup and login check the password first, then email a 6-digit code and return a challenge (not a token). The code is stored only as a keyed HMAC-SHA256 hash, expires after 5 minutes, works once, allows 5 wrong attempts and has a 60-second resend wait (resend replaces the code and resets attempts). `verify` returns the normal user token. Codes are never logged or included in responses. Eval tokens and MCP still need no OTP. |
| Demo UPI payment | `GET /api/orders/{id}/payment`, `POST /api/orders/{id}/payment/simulate`, `GET /api/payments/qr/{token}` | Shown after chat/group order confirmation and from each order card. The amount always comes from the stored server order total; the `upi://pay` link and locally generated QR SVG (via `segno`, served from this server) use the placeholder UPI ID and show **“DEMO: do not send money”**. “Simulate payment” marks the order **“Demo paid”**; it accepts no amount or credentials. The panel never asks for a UPI PIN, card or bank details, and cancelled orders cannot be paid. Owner-only. |

## Tests
    pip install pytest && python -m pytest -q
    python -m tests.mcp_smoke            # needs the server running

`tests/test_features.py` covers the original features (location radius/ETA/cart clearing,
reorder re-checks, meal windows, quick filters, group orders). `tests/test_food_cards.py`
covers representative images, credits, placeholders and image serving. `tests/test_otp.py`
covers the email OTP rules and email-provider safety. `tests/test_payments.py` covers the demo
payment total, placeholder UPI link, QR SVG, ownership, cancelled orders and the no-credentials
rule. `tests/test_evals.py` covers the remote eval checks.

## Deploy (Render)
New > Blueprint > pick this repo. Set BASE_URL (your https URL) and LLM_API_KEY. To enable
email OTP login also set one email provider (`EMAIL_WEBHOOK_URL` + `EMAIL_WEBHOOK_TOKEN`, or
`RESEND_API_KEY` / `BREVO_API_KEY` + `MAIL_FROM`; SMTP only on a paid instance) and `OTP_HASH_KEY`; `DEMO_UPI_ID` is optional. Set secrets in the
Render dashboard, never in the repo.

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
