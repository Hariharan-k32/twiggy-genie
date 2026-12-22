# Architecture

    Browser --SSE--> Genie agent --MCP (Streamable HTTP, user token)--> MCP tools --> shop.py --> SQLite
    Claude / Cursor / Inspector --------------MCP-------------------------^

| File | Job |
|---|---|
| app/rules.py | diet, allergen, opening, ETA rules (pure functions) |
| app/shop.py | search, cart, preview, order, tracking |
| app/server.py | MCP tools, typed schemas, auth endpoints |
| app/agent.py | model loop and the confirmation gate |
| app/llm.py | streaming OpenAI-compatible client |
| app/web.py, web/ | chat UI, cart panel, live tracking |
| app/security.py | rate limits, size limit, headers |

## Decisions
- **Confirmation id in code:** a prompt can be talked around. The id is random, per user,
  single use, expires in 5 minutes and is tied to a hash of the cart and address.
- **The model has no place_order tool in Genie.** Only an exact "yes" from the user after a
  preview makes the code call it. Above 2000 rupees it takes a second "yes".
- **Ask or act:** the model asks one question when it cannot choose food; otherwise it acts,
  because nothing is ordered without a preview and a yes.
- **Injection:** restaurant descriptions are never stored. No tool can change the address.
- **Order simulator:** status is computed from the order's age.

## Limits
- Chat history lives in memory and SQLite is a local file: both reset on a redeploy.
- One server process only (in-memory sessions and rate limits).
- Outside MCP clients can set confirm_high_value themselves; the server cannot see their user.
- ETA uses straight-line distance from the city centre unless the profile has lat/lng.
