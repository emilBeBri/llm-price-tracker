# Project TODO
tags = #moc #todo

- [x] !! Recover the Google source: ai.google.dev now serves markdown `{% table %}` blocks and GoogleSource (HTML + table.pricing-table) parses zero models; the usage-price parser has the same HTML dependency. Approved as D2. #sources #google #bug id:71a8 added:2026-11-09
- [ ] !! Rewrite the MistralSource parser: its pricing page moved to Model-link tables (Input / Cached input / Output), and the API id now only lives on each model page or in /llms/models/llms.txt #pricing #sources id:ebc8 added:2026-12-09
- [ ] !! Decide GroqSource's fate: console.groq.com returns 403 for every path from this network, whatever the UA — not a parser problem #pricing #sources id:8065 added:2026-12-09
- [ ] ! Decide whether a source marked broken on a usage fee should still contribute its token prices to `reconcile` (the tier channel already ignores ok) #pricing #architecture id:081a added:2026-12-09
