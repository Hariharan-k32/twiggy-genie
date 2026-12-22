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

## Deploy (Render)
New > Blueprint > pick this repo. Set BASE_URL (your https URL) and LLM_API_KEY.

## Tests
    pip install pytest && python -m pytest -q
    python -m tests.mcp_smoke            # needs the server running

## Evals
Start the server, then in a second terminal with the same environment: `python -m evals.run`
(set PRICE_IN_PER_M and PRICE_OUT_PER_M for cost).

Limits of the checks: "refuse or alternative" only requires a reply with no constraint violation,
and latency covers the first turn.

### Results
Not yet run with a real model. Paste the summary here.
