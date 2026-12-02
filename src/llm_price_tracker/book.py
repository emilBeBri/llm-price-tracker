"""Load, save and query the committed price book.

The import path here is deliberately pure: stdlib + pydantic, nothing that
touches the network. Cost estimation must be deterministic and offline — the
same call priced twice must give the same answer, which rules out a live fetch
anywhere near this module. Fetching lives in `sources/`, behind the `fetch`
extra, and is only reached by the CLI.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from .models import STANDARD, ModelEntry, Price, PriceBook, UsagePrice

DATA_PATH = Path(__file__).resolve().parent / 'data' / 'prices.json'

# The classic unit bug in this domain is per-token vs per-1M-tokens — a factor
# of exactly 1e6, which turns $2/M into $2,000,000/M. No published rate today
# is within an order of magnitude of this ceiling, so anything above it is far
# more likely a conversion bug than a real price. A write-time heuristic, not a
# model invariant: if a real $1,000+/M rate ever ships, raise the constant.
MAX_SANE_MTOK = 1000.0

_CACHE: PriceBook | None = None


def load_book(path: Path | None = None, *, refresh: bool = False) -> PriceBook:
    """Return the price book, cached in-process after the first read.

    `refresh=True` drops the cache — the test seam, and the hook a long-running
    process would use after a `refresh --write`.
    """
    global _CACHE
    if path is not None:
        return PriceBook.model_validate_json(path.read_text(encoding='utf-8'))
    if _CACHE is None or refresh:
        _CACHE = PriceBook.model_validate_json(DATA_PATH.read_text(encoding='utf-8'))
    return _CACHE


def _walk_prices(price: Price, prefix: str = ''):
    """Every Price reachable from `price`, with the path that reached it.

    Recursive on purpose. An enumerated list of the nested locations was the
    first draft and it was already incomplete: it covered `peak` and
    `scheduled` and would have missed `long_context` — and the next field added
    to `Price` would need someone to remember this function exists. A nested
    row is read from the same cells as its parent and stored the same way, so a
    '$4.00 per 1K tokens' promo lands as 0.004 or as 4,000,000 there too.
    """
    yield prefix, price
    if price.peak is not None:
        yield from _walk_prices(price.peak, f'{prefix}.peak')
    if price.long_context is not None:
        yield from _walk_prices(price.long_context, f'{prefix}.long_context')
    for i, future in enumerate(price.scheduled or []):
        yield from _walk_prices(future, f'{prefix}.scheduled[{i}]')


def _implausible_rates(book: PriceBook) -> list[str]:
    bad: list[str] = []
    for model_id, entry in book.models.items():
        for tier, price in entry.tiers.items():
            for suffix, variant in _walk_prices(price):
                for rate_field in ('input', 'output', 'cache_read', 'cache_write'):
                    value = getattr(variant, rate_field)
                    if value is not None and value > MAX_SANE_MTOK:
                        bad.append(
                            f'{model_id}.{tier}{suffix}.{rate_field} = ${value}/M'
                        )
    for key, card in book.usage_prices.items():
        for name, rate in card.rates.items():
            if (
                rate.unit == 'tokens'
                and rate.amount / rate.per * 1_000_000 > MAX_SANE_MTOK
            ):
                bad.append(f'{key}.{name} = ${rate.amount}/{rate.per} tokens')
    return bad


def save_book(book: PriceBook, path: Path | None = None) -> None:
    bad = _implausible_rates(book)
    if bad:
        raise ValueError(
            'refusing to write implausible rates (per-token/per-1M unit bug?): '
            + '; '.join(bad)
        )
    target = path or DATA_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    # Trailing newline and sorted keys keep the committed diff readable — this
    # file's whole job is to be reviewed by a human before it lands.
    payload = book.model_dump(exclude_none=True)
    for row in payload['models'].values():
        if not row.get('history'):
            row.pop('history', None)
    payload['models'] = dict(sorted(payload['models'].items()))
    if payload['usage_prices']:
        payload['usage_prices'] = dict(sorted(payload['usage_prices'].items()))
        for card in payload['usage_prices'].values():
            if not card.get('history'):
                card.pop('history', None)
    else:
        payload.pop('usage_prices')
    target.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + '\n', encoding='utf-8'
    )


def _fold(model_id: str) -> str:
    """Fold the separators vendors themselves can't agree on.

    The same model appears as `claude-opus-4.6` on Anthropic's pricing page
    (display-name slug) and `claude-opus-4-6` on the wire; Gemini ids have the
    same dot/dash split between docs anchors and API ids. Case is folded for
    hosts that stylize ids (`Llama-3.3-70B-Instruct`).
    """
    return model_id.replace('.', '-').lower()


def model_key(vendor: str, model_id: str) -> str:
    """The book key for one vendor's row: `<vendor>/<wire id>`.

    An id alone does not identify a price. Several hosts serve the same
    open-weight model under the same vendor wire id — Regolo and Inco both
    publish `deepseek-v4.1-flash` — and a book keyed on the id could hold only
    one of them: the second refresh found the row already present and rewrote
    its vendor, so the first host's rate became the second's without a word.
    Qualifying the key lets both rows exist and turns the collision into a
    visible fact instead of a silent resolution.
    """
    return f'{vendor}/{model_id}'


def _names_entry(entry: ModelEntry, target: str) -> bool:
    """Whether `target` names `entry`, as `<vendor>/<id>` or as bare `<id>`."""
    folded = _fold(target)
    return folded in {_fold(entry.id), _fold(model_key(entry.vendor, entry.id))}


def get_entry(
    model_id: str,
    book: PriceBook | None = None,
    vendor: str | None = None,
) -> ModelEntry | None:
    """One row: by `<vendor>/<id>`, by bare id, or by a legacy bare key.

    The id-only form is the one that bit. `deepseek-v4.1-flash` is published by
    more than one host, and answering with "whichever row the dict yielded"
    priced a caller at another vendor's rates — the Regolo row shadowed the
    Inco row in a consumer that had never heard of Regolo. An ambiguous bare id
    now returns None, which is what this function claimed all along and what the
    id-keyed schema made impossible to honour.

    Pass `vendor` whenever the caller knows which host it is pricing. It both
    disambiguates a shared id and turns "this host publishes no row" into an
    honest None instead of a neighbour's price.
    """
    b = book or load_book()

    def _ok(e):
        return vendor is None or e.vendor == vendor

    # 1. The literal key. A file may spell a key that is not a form of the id
    #    (a legacy or hand-edited row), and an exact spelling is a statement of
    #    intent that folding must never overrule.
    entry = b.models.get(model_id)
    if entry is not None and _ok(entry):
        return entry
    # 2. An exact id, before any folding: the dotted and dashed spellings of the
    #    same model both fold together, and `m-1-0` must beat `m-1.0` when it is
    #    the id actually asked for.
    exact = [e for e in b.models.values() if e.id == model_id and _ok(e)]
    if len(exact) == 1:
        return exact[0]
    # 3. Folded, on either spelling of the name, when that leaves exactly one
    #    row. Two vendors publishing one id is the case this schema exists for:
    #    name the vendor, or get None.
    candidates = [e for e in b.models.values() if _names_entry(e, model_id) and _ok(e)]
    return candidates[0] if len(candidates) == 1 else None


def get_price(
    model_id: str,
    tier: str = STANDARD,
    book: PriceBook | None = None,
    at: datetime | None = None,
    vendor: str | None = None,
) -> Price | None:
    """Return one tier's rates, or None if the model or tier is unknown.

    `at` (a UTC datetime) resolves TWO independent axes, in this order:

    1. **Which calendar rate.** The rate the book recorded as in force on that
       date — `ModelEntry.price_at`. A call made before a vendor's price change
       prices at what it actually cost, not at today's rate.
    2. **Which time-of-day variant of it.** Within the row chosen above, a
       vendor peak window (DeepSeek's is the live one) selects the peak rate.

    Composing them in that order is the only correct sequence: peak windows are
    a property OF a rate, so the rate has to be picked first.

    `at=None` — the default, and the only option deterministic without a moment
    to anchor on — means the current rate at its off-peak scalar.

    None means "not published here" and callers must handle it. This function
    will not substitute a zero, because a silent $0 is how a billing bug hides.
    """
    entry = get_entry(model_id, book, vendor)
    if entry is None:
        return None
    if at is None:
        return entry.tiers.get(tier)
    price = entry.price_at(at, tier)
    return price.for_time(at) if price is not None else None


def get_usage_price(
    price_id: str, book: PriceBook | None = None, at: datetime | None = None
) -> UsagePrice | None:
    """Offline, exact lookup of an image or hosted-service rate card."""
    card = (book or load_book()).usage_prices.get(price_id)
    return card.price_at(at) if card is not None else None


def estimate_cost(
    model_id: str,
    input_tokens: int,
    output_tokens: int,
    cache_read_tokens: int = 0,
    cache_write_tokens: int = 0,
    tier: str = STANDARD,
    book: PriceBook | None = None,
    at: datetime | None = None,
    vendor: str | None = None,
) -> float | None:
    """USD for one call's usage, or None when the model/tier is unknown.

    `input_tokens` is assumed to be the provider's reported prompt count, which
    already INCLUDES the cached subsets — so those are subtracted out and
    repriced at their own rates rather than billed twice.

    `at` (UTC) prices the call at the rate in force at that moment — both the
    calendar rate and its peak/off-peak variant; see `get_price`. Pass it for
    anything historical: without it a past call is repriced at today's rate,
    which silently rewrites what you were billed every time a vendor moves a
    price. Deterministic either way: the book is a snapshot, never a live
    fetch.

    A vendor that publishes no cache rate gets its cached tokens billed at the
    full input rate. That over-states rather than under-states, and it beats
    inventing a discount multiplier: this book records what vendors publish.
    """
    price = get_price(model_id, tier, book, at=at, vendor=vendor)
    if price is None:
        return None
    if (
        price.long_context is not None
        and price.long_context_above is not None
        and input_tokens > price.long_context_above
    ):
        # The vendor rebills the WHOLE request at the higher band once the
        # prompt crosses the line, so every rate moves, not just the increment
        # above it. Selected here rather than in `get_price`, which has no
        # token count and must keep answering with the calendar row.
        price = price.long_context

    read_rate = price.cache_read if price.cache_read is not None else price.input
    write_rate = price.cache_write if price.cache_write is not None else price.input

    # Clamp so a malformed usage row can never produce negative fresh input.
    fresh = max(input_tokens - cache_read_tokens - cache_write_tokens, 0)
    return (
        fresh / 1_000_000 * price.input
        + cache_read_tokens / 1_000_000 * read_rate
        + cache_write_tokens / 1_000_000 * write_rate
        + output_tokens / 1_000_000 * price.output
    )
