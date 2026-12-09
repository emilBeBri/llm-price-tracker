# A missing usage fee marks the source broken, and broken sources leave the diff
tags = #gotcha #pricing #sources #alerting

`Source.fetch` marks a source `ok=False` when an `expect_usage` id goes
missing, even though its token tables parsed perfectly — and `reconcile` skips
`not ok` results wholesale. Anthropic's web-search fee and OpenAI's image fees
both vanished from their pages in December 2026, and the two most important
vendor tables left the standard diff with them: 17 book rows read as "no source
mentioned" while both parsers were returning correct rates the whole time.

The asymmetry was already acknowledged one channel over: `apply_tier_prices`
deliberately does NOT gate on `result.ok`, saying a source can be partly broken
while its token tables are fine. The standard channel did gate. Repairing a
usage-price anchor was therefore a token-price fix as much as a fee fix — which
is why the OpenAI repair surfaced `gpt-5.6-sol`'s $4/$20 -> $5/$30 move that had
been sitting unobserved.

The fix is per-channel validity, not a blanket removal of the gate.
`SourceResult.tokens_ok` is required and keyword-only, computed inside `fetch`
BEFORE either failure return: `prices` non-empty, and at least one `expect`
sentinel matched when one is configured. `reconcile` gates on that instead of on
`ok`, so a rejected token payload — the "both guards failed" case, where the
reported note is the usage one — still cannot reach the diff. The flag is
computed first for exactly that reason: matching on the diagnostic text would
authorize the rows the guard exists to refuse.

A broken source still outranks the watch policy for the exit code, and that part
is right: a parser returning nothing is exactly when name-based filtering is
least trustworthy. See [[alert-tiers-are-not-data-tiers]].

# sources

conversation 2026-12-09 — repairing the four broken sources — uid: 23aa7fbb2809
