# Security review (manual, not a penetration test)

| Attack | Defence |
|---|---|
| SQL injection | parameterised queries |
| Cross-site scripting | textContent only, Content-Security-Policy |
| CSRF | bearer header, no cookies |
| Reading others' orders (IDOR) | every query filters by user_id (tested) |
| Others' favourites, ratings, insights | all scoped to the bearer user; rating only on own DELIVERED orders (tested) |
| Profile tampering | allowlist accepts only diet, allergens, budget; city/address rejected |
| Password reset abuse | 6-digit codes stored only as keyed HMAC hashes, single-use, 5-minute expiry, 5 wrong attempts, 60-second resend wait, wrong city/address attempts lock for 15 min after 5 failures, reset invalidates all tokens (tested) |
| Password theft | scrypt with salt; tokens stored hashed |
| Brute force, spam | per-client rate limits |
| Huge requests | 64 KB limit on declared length (the MCP SDK also caps bodies) |
| Prompt injection | descriptions dropped, order gate in code |
| Bad input | diet, allergen, budget, location validation |
| Unsafe image paths | `/images/{filename}` allows only flat `[a-z0-9_]+` names from the local `web/images/` allowlist; remote URLs and traversal are rejected, CSP keeps `default-src 'self'` |

## Open risks
- /api/eval/token is public because the challenge tests require it.
- Rate limits trust the last X-Forwarded-For entry, so they assume a hosting proxy.
- No email verification or logout-everywhere button; password reset uses an emailed 6-digit code when an email provider is configured, otherwise verification against the saved city and delivery address (new signups must provide an address and city; older accounts without a saved address cannot reset until a provider is configured).
- Dependencies were checked by web search, not with a scanner. Run `pip-audit` before submitting.
