# index
tags = #moc #index

The agent's memory Zettelkasten. Atomic notes capture observations,
decisions, and learnings from sessions. `raw/` holds external docs the
user has supplied — the agent NEVER writes into raw/.

# topics

## sources & corroboration
- [[openrouter-aggregator-status]] — OpenRouter widens detection, never write
  authority; `-1` sentinel, Decimal scaling, conflict-table split
- [[deferred-structural-prices]] — price history / off-peak / context tiers
  deferred with explicit triggers; research-report claims adopted vs rejected
- [[wrong-document-200]] — DeepSeek's trailing slash; a 200 serving another page
  entirely, and why `expect` cannot catch that shape
- [[peak-windows-carry-a-weekday-restriction]] — DeepSeek's Mon-Fri qualifier
  read past the zone; `TimeWindow.days`, why an unreadable one drops the
  window, and the 2026-12 holiday carve-out that dropped peak from two rows
- [[retired-ids-that-still-bill]] — a retired id whose name still resolves and
  bills; mirror the row + keep history, why `alias_of` was rejected, and the
  re-mirror queue hiding in `check`'s unmentioned-rows counter
- [[announced-rates-are-dated-facts]] — Promo cells carry a second, dated
  amount; `Price.scheduled`, the `announced` drift class that must not alert,
  promotion on arrival, and why a withdrawn announcement has to vanish
- [[backfill-writer-is-now-a-verifier]] — the history migration became a
  verifier: `--write` refuses a timeline git cannot reproduce, so a curated
  correction cannot be re-derived away
- [[a-usage-fee-failure-blinds-the-token-table]] — an `expect_usage` miss marks
  the source broken, and `reconcile` used to drop it entirely; `tokens_ok` now
  gates the diff so a vanished image fee no longer hides 17 vendor token rows
- [[a-source-may-need-a-second-document]] — Mistral's page links out for its API
  ids; `companion_url` + `parse(body, companion)`, a failure that parses nothing,
  and a slug→id map that never erases itself
- [[groq-is-parked-not-retired]] — console.groq.com 403s every path from this
  host; the source leaves SOURCES, its rows and parser stay, and the nightly run
  stops reporting a failure nobody can fix
- [[inco-publishes-a-json-catalogue]] — a JSON API, not a page; the tier is
  inside the wire id, cached_input is the cache read, and the catalogue lists
  the relayed ids an EU account cannot call

## parsing vendor pages
- [[usage-price-cards]] — vendor-ingested image modalities, hosted fees and
  Azure's embedded regional prices, separate from chat-token rows
- [[parse-the-table-not-the-heading]] — z.ai moved its flagships into a new
  section; qualify tables by shape, and when a heading anchor is still right
- [[a-money-cell-can-lie-about-its-unit]] — struck-through list prices and
  `$0.039 per image` under a per-1M-token header; why neither guard sees them
- [[image-models-record-the-image-modality-row]] — an image model publishes a
  rate per modality; why the book takes the published Image row and not the
  text-in/image-out blend a generation call actually pays
- [[the-markdown-rendering-can-empty-its-tables]] — Mintlify's `.md` ships
  `<tbody />` for a table the HTML still carries in its RSC payload; read the
  payload, and grep the HTML for the model id before calling a source dead
- [[google-pricing-negotiates-markdown-and-html-tables]] — Accept decides
  whether aistudio.google.com answers with its SPA shell or rendered markdown;
  the tables are HTML `<table>` under a `Standard` line now, ids in `{#id}`

## alerting & exit codes
- [[alert-tiers-are-not-data-tiers]] — watched vs background drift, `watch.toml`,
  version parsing across vendor id shapes, why a broken source still wins

## parsing vendor pages
- [[a-renamed-column-deletes-a-fact]] — OpenAI renamed `cache writes` to
  `30m write`; a needle that stops matching records "unpublished", and the
  history push archives the right answer

## prompt-size bands
- [[bands-are-now-in-the-book-for-two-vendors]] — Anthropic, OpenAI and Google
  cliffs recorded with first-observed dating; worth 37% of a real bill, and
  still inert downstream because no adapter copies `long_context`

## book identity & keys
- [[vendor-qualified-book-keys]] — one wire id can carry two vendors' rows;
  `<vendor>/<id>` keys, ambiguity answered with None, and the legacy-key
  resolution that keeps a refresh from duplicating a row

## consumers & the delivery seam
- [[consumers-bind-the-package-not-the-json]] — both apps import `load_book`
  and read our objects, so new fields are inert and removals break; the real
  fragility is `cache_write` vs `cache_creation` across the seam

# orphans

[[new-model-tier-rows-arrive-one-refresh-later]]
[[a-usage-fee-failure-blinds-the-token-table]]
[[a-source-may-need-a-second-document]]
[[groq-is-parked-not-retired]]
# project state

[[AGENT-TODO]] — project todo MOC, managed by the todo_* tools.
