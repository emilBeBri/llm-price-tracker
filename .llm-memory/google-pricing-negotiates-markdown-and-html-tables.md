# aistudio.google.com pricing: Accept decides markdown vs SPA, and the tables are HTML now
tags = #google #gotcha #scraping

Both vendor sources read broken on 2026-12-20 (`check`: google "parsed 0
models", openai "long-context caption: 0 occurrences"), which is why
`gemini-helium` had not reached the book.

**Google.** `ai.google.dev/gemini-api/docs/pricing` 301s to
aistudio.google.com, and the host content-negotiates. `Accept: text/html`
gets the 196 KB SPA shell — no tables, zero models. `Accept: text/markdown`
gets the rendered page (123 KB) that `GoogleSource.parse` reads. The source
never set `accept`, so it was quietly asking for the shell. Fixed in the class
attr (`accept = 'text/markdown,text/plain,*/*'`), same rule as `OpenAISource`.

The page shape also changed with the move: the MDX `{% tab title="Standard" %}`
/ `{% table %}` blocks with `*`-bulleted rows are gone. It is now
`## Gemini Helium {#gemini-helium}` — the wire id in an `{#id}` heading anchor
— followed by a bare `Standard` label line and an HTML `<table>` whose third
column is `Paid Tier, per 1M tokens in USD`. `_md_sections` reads the `{#id}`
anchor and `_md_paid_column` parses the `<table>` under the `Standard` line
with selectolax, collapsing cell whitespace. The section text still carries
HTML entities (`prompts &lt;= 200k`), so the unescape in `_md_sections` stays
load-bearing: the band regex only fires after it.

**OpenAI.** Only the caption sentence was reworded:

    For models and service tiers with **Long** rates, use **Short** for
    requests with up to 272,000 input tokens, including cached input. Above
    272,000 input tokens, Long rates apply to all input and output tokens in
    that request.

(was `Short context: ≤272K input tokens. Long context: >272K input tokens.`).
`_CAPTION` now reads both numbers as absolute counts and still raises unless
exactly one sentence exists and the two agree.

**Fold result (2026-12-20):** `google/gemini-helium` $1.5/$7.5 cache 0.075,
`mistral/mistral-5-flash` $0.21/$0.6, `mistral/mistral-5-nano` $0.105/$0.3.
`gemini-decision-2` is NOT in the book: its output column reads `Not
applicable (0 output tokens)` and the parser skips any model without an output
rate — `gemini-decision-1` has never been there either.

See [[parse-the-table-not-the-heading]] for the shape-over-position rule
and [[the-markdown-rendering-can-empty-its-tables]] for the sibling case where
a markdown rendering drops what the HTML still carries.
