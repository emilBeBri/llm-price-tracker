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

# sources

conversation 2026-12-24 — Inco's catalogue became a tracker source — uid: 2632dcdb1696
