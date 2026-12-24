# A price page can name its models somewhere else, so the Source port carries one companion
tags = #architecture-decision-record #sources #parsing

Mistral's pricing page stopped publishing API ids: it lists display names that
link to `/llms/models/<slug>/llms.txt`, and the callable id lives on the model
page or in `/llms/models/llms.txt`. The docs slug is not the id — writing
`mistral-large-4-0` into the book beside `mistral-large-4` would duplicate the
row and split its rate history.

The port answers with exactly one hook: `companion_url` on `Source`, plus a
defaulted `companion` argument on `parse(body, companion)`. `fetch` acquires the
companion with the same Accept header, between the page and the parse, so
parsing stays pure and nothing is stored on the singleton registered in
`sources/__init__.py`. Sources that need no second document ignore both.

A companion failure returns BEFORE parsing: the page body is kept for
post-mortem, the payloads are empty, and the note names the failed document. It
must not read as "parsed 0 rows" — the page was never parsed, and that note
would send the next reader hunting a page change that did not happen. Without
the index the parser cannot name its rows, and falling back to slugs is the
identity bug the join exists to prevent.

Slug→id mapping takes the first NON-EMPTY id per slug: an index that lists a
model twice, once bare, must not erase the mapping it already had. See
[[vendor-qualified-book-keys]] for why the id, not the slug, is the key.

The docs moved again in December 2026: model cells now link
`[Mistral Large 4](/models/mistral-large-4-0.md)` (was
`/llms/models/<slug>/llms.txt`), and the index is `/models.md` (the old
`/llms/models/llms.txt` 301s there). Same join, new link shape: `_LINK` matches
`/models/<slug>.md` and `companion_url` is the new index. A parser returning 0
models for a *link* change is the tell — the table shape was identical.

# sources

conversation 2026-12-09 — repairing the Mistral parser — uid: 23aa7fbb2809
