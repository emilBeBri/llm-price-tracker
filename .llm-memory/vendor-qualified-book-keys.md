# A book key is `<vendor>/<id>`, because one id does not identify a price

tags = #architecture-decision-record #book #identity #pricing

`PriceBook.models` was keyed on the vendor's wire id alone, while a price belongs
to a **(vendor, wire id)** pair. Those are not the same thing, and the difference
is not academic: several hosts resell the same open-weight model under the same id.
Regolo published `deepseek-v4.1-flash` at 0.495/1.98, Inco publishes the same id at
0.30/1.20, and the id-keyed book could hold exactly one of them — the refresh merge
found the row already present and rewrote its `vendor` field, so the second host
silently took over the first host's row.

The consumer-visible symptom: `get_entry('deepseek-v4.1-flash')` answered with
Regolo's row to a caller that had only ever heard of Inco, overstating every figure
by 1.65x, and no validation caught it because `validate_price_registry` compares key
sets and never the resolved rate.

Keys are `<vendor>/<id>` now:

- `model_key(vendor, model_id)` is the one place a key is spelled.
- `get_entry(model_id, book, vendor=None)` resolves a qualified key, a bare id, or
  a legacy bare key. An exact key wins, then an exact id, then a dot/dash-folded
  match — and a bare id that more than one vendor publishes returns **None**. That
  is what the function's docstring always claimed; the id-keyed schema made it
  impossible to honour, since there was never more than one row to be ambiguous
  about.
- `apply_deltas` and `apply_tier_prices` resolve through `_row_key`, so a row
  already in the book under an older spelling keeps that key instead of being
  duplicated. A row whose vendor is still the `unknown` placeholder is promoted in
  place; any other vendor mismatch is a genuinely different row and gets its own
  key.
- The committed book was migrated in one pass (`save_book`, sorted keys), so the
  diff reorders the whole `models` object — that is the shape change, not a
  repricing.

Anything reading `book.models` keys as model ids is now wrong: iterate `.values()`
and use `entry.id`. Two consumers in bebri-chat were exactly that, and both had
silently degraded before being caught.

# sources

conversation 2026-12-02 — adding Inco AI to bebri-chat exposed the collision — uid: 711d9cdcba3b
