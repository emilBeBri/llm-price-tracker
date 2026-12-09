# A missing usage fee marks the source broken, and broken sources leave the diff
tags = #gotcha #pricing #sources #alerting

`Source.fetch` marks a source `ok=False` when an `expect_usage` id goes
missing, even though its token tables parsed perfectly — and `reconcile` skips
`not ok` results wholesale. Anthropic's web-search fee and OpenAI's image fees
both vanished from their pages in December 2026, and the two most important
vendor tables left the standard diff with them: 17 book rows read as "no source
mentioned" while both parsers were returning correct rates the whole time.

The asymmetry is already acknowledged one channel over: `apply_tier_prices`
deliberately does NOT gate on `result.ok`, with a comment saying a source can be
partly broken while its token tables are fine. The standard channel still gates.
Until it doesn't, repairing a usage-price anchor is a token-price fix as much as
a fee fix — which is why the OpenAI repair surfaced `gpt-5.6-sol`'s $4/$20 ->
$5/$30 move that had been sitting unobserved.

A broken source still outranks the watch policy for the exit code, and that part
is right: a parser returning nothing is exactly when name-based filtering is
least trustworthy. See [[alert-tiers-are-not-data-tiers]].

# sources

conversation 2026-12-09 — repairing the four broken sources — uid: 23aa7fbb2809
