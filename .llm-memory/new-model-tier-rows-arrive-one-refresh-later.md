# A model new to the book gets its tier rows one refresh later
tags = #architecture-decision-record #tiers #refresh

`apply_tier_prices` refuses a tier price for a model the book does not yet
hold — deliberately: a tier rate for an unknown id is a parser reading a table
we do not track, not evidence of a new model. The cost of that guard is a
one-run lag that is invisible unless you watch for it.

Observed on the GPT-6.3 Astra release (vendor page 2026-12-11). The first
`refresh --write` folded the STANDARD row only ($8/$40, cache read 0.40, write
10.00, >272K band $16/$60). The Fast table on the same page already listed
`gpt-6.3-astra` at $16/$80, and the run reported nothing about it. A second
`refresh --write` immediately folded `tier fast openai/gpt-6.3-astra ->
$16.00/$80.00` with no new vendor data: the row now existed, so the tier
promotion had a target.

Operational rule: after a release, run the refresh TWICE (or let the nightly
pick up the tier on the next pass) before trusting tier prices downstream.
Consumers that gate on a priced tier stay one run behind — bebri-chat's
`FAST_MODELS` is set-equality with the book's fast rows, so a model released
today is offered Standard-only until the second run, and its Ultra/Fast badge
appears a day late rather than wrong.

Not a bug to fix by relaxing the guard. If the lag ever matters, the fix is to
fold standard and tier observations of the SAME run together (a model
introduced by that run), not to accept tier rows for ids nothing else saw.

# sources

conversation 2026-12-12 — GPT-6.3 Astra release check and the two-run fold — uid: fe849eb6c0c7
