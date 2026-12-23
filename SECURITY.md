# Security review (manual, not a penetration test)

| Attack | Defence |
|---|---|
| SQL injection | parameterised queries |
| Cross-site scripting | textContent only, Content-Security-Policy |
| CSRF | bearer header, no cookies |
| Reading others' orders (IDOR) | every query filters by user_id (tested) |
| Others' favourites, ratings, insights | all scoped to the bearer user; rating only on own DELIVERED orders (tested) |
| Profile tampering | allowlist accepts only diet, allergens, budget; city/address rejected |
| Password theft | scrypt with salt; tokens stored hashed |
| Brute force, spam | per-client rate limits |
| Huge requests | 64 KB limit on declared length (the MCP SDK also caps bodies) |
| Prompt injection | descriptions dropped, order gate in code |
| Bad input | diet, allergen, budget, location validation |

## Open risks
- /api/eval/token is public because the challenge tests require it.
- Rate limits trust the last X-Forwarded-For entry, so they assume a hosting proxy.
- No email verification, logout-everywhere or password reset.
- Dependencies were checked by web search, not with a scanner. Run `pip-audit` before submitting.
