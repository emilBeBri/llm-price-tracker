# Project TODO
tags = #moc #todo

- [x] !! Recover the Google source: ai.google.dev now serves markdown `{% table %}` blocks and GoogleSource (HTML + table.pricing-table) parses zero models; the usage-price parser has the same HTML dependency. Approved as D2. #sources #google #bug id:71a8 added:2026-11-09
- [x] !! Rewrite the MistralSource parser: its pricing page moved to Model-link tables (Input / Cached input / Output), and the API id now only lives on each model page or in /llms/models/llms.txt #pricing #sources id:ebc8 added:2026-12-09
- [x] ! Decide whether a source marked broken on a usage fee should still contribute its token prices to `reconcile` (the tier channel already ignores ok) #pricing #architecture id:081a added:2026-12-09
- [ ] ! Groq is parked from SOURCES after a 403 on every path since 2026-12-08. Put GroqSource() back and re-run check when the block lifts or a key appears #sources #environment id:1c29 added:2026-12-10
- [x] ! MistralSource parses 0 models: docs.mistral.ai moved model links from /llms/models/<slug>/llms.txt to /models/<slug>.md and the model index now lives at /models.md (the old companion URL 301s there); the nightly check exits 2 until the parser follows. #sources #mistral #bug id:cabc added:2026-12-24
- [ ] ! Refresh inco/kimi-k3.1-pro:fast back to list price after Inco's holiday promo ends (2027-01-01 19:00 ET = 2027-01-02 00:00 UTC): the book holds the promo rate 2/10/0.1 recorded 2026-12-25, the catalogue reverts to 4/20/0.2, `check` alerts once, then `refresh --write` folds it back. See [[inco-publishes-a-json-catalogue]] #pricing #inco id:d9a4 added:2026-12-25
