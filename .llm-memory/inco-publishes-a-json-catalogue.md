# Inco publishes its catalogue as JSON, with the tier inside the id
tags = #sources #pricing #parsing #inco

`GET https://api.inco.ai/v1/models` answers 200 unauthenticated with a JSON
`data` array; each entry has an `id` and `pricing: {input, cached_input,
output}` in USD per 1M tokens. There is no HTML or markdown document and no
companion index — `IncoSource` parses the JSON directly, and
`Accept: application/json` is the whole contract.

- The service tier lives inside the model id: `:fast` bills exactly 2x standard.
  Standard is spelled bare for some ids (`glm-5.3-flash`) and `:standard` for
  others (`kimi-k3.1-pro:standard`). The id is the vendor's wire id and the book
  key is `inco/<id>`, colons included — folding or stripping the tier would
  lose which rate a call is billed at.
- `cached_input` is the cache-read rate. No cache-write rate is published, so
  `cache_write` stays None.
- The unauthenticated catalogue is the account-independent superset (8 ids). An
  EU/UK account's authenticated listing drops the relayed models Inco 403s, but
  the book records what the host PUBLISHES — availability is a consumer fact.
- Two ids are shared with other hosts (`deepseek-v4.1-flash` with Regolo,
  `glm-5.3-flash` with z.ai); see [[vendor-qualified-book-keys]].
- The catalogue carries no promo field and no end date: a temporary
  time-of-day discount is published as the live price itself. On 2026-12-25
  (09:47 ET, inside Inco's holiday promo of 7am-7pm ET through Jan 1)
  `kimi-k3.1-pro:fast` read `2 / 0.1 / 10` — half the `4 / 0.2 / 20` the book
  held — so a refresh inside the window records the promo as a standing
  change (`effective_from` = first observed) and the reversion only lands
  when a later refresh runs outside the window (after 2027-01-01 19:00 ET =
  2027-01-02 00:00 UTC). The daily `check` timer fires 23:00-23:45 UTC, inside
  the window, so a book left at list price alerts every promo evening until
  refreshed. Recorded 2026-12-25: 4/20/0.2 -> 2/10/0.1, 4/20/0.2 moved to
  history; refresh again after 2027-01-02 00:00 UTC to fold the revert.

# sources

conversation 2026-12-24 — Inco's catalogue became a tracker source — uid: 2632dcdb1696
conversation 2026-12-25 — Inco holiday promo recorded by refresh — uid: ffa7f2306d9c
