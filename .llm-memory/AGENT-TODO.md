# Project TODO
tags = #moc #todo

- [x] !! Recover the Google source: ai.google.dev now serves markdown `{% table %}` blocks and GoogleSource (HTML + table.pricing-table) parses zero models; the usage-price parser has the same HTML dependency. Approved as D2. #sources #google #bug id:71a8 added:2026-11-09
- [x] !! Rewrite the MistralSource parser: its pricing page moved to Model-link tables (Input / Cached input / Output), and the API id now only lives on each model page or in /llms/models/llms.txt #pricing #sources id:ebc8 added:2026-12-09
- [x] ! Decide whether a source marked broken on a usage fee should still contribute its token prices to `reconcile` (the tier channel already ignores ok) #pricing #architecture id:081a added:2026-12-09
- [ ] !! Groq: every path tried returns HTTP 403 with two different User-Agents; the cause is unestablished. Decide whether to retire the source or wait for the block to lift #pricing #sources id:b290 added:2026-12-09
