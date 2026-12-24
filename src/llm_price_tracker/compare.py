"""Reconcile what the sources said, and diff the result against the book.

Pure: takes already-fetched results, returns verdicts. No network, so it is
directly testable with hand-built inputs.

Two rules here are the whole point of the module:

1. **Match on exact ids only.** Fuzzy matching across sources produced garbage
   at a 0.72 similarity threshold — `glm-4.5-flash` matched *Gemini 1.5 Flash*,
   `grok-4.3` matched *Grok 3*, `claude-haiku-4-5` matched *Claude 3 Haiku*.
   Exact matching cut ~89 noisy proposals to ~10 real ones. A model that only
   one source names is reported as `single`, never guessed at.

2. **Conflicts are reported, not resolved.** When two sources disagree, neither
   is automatically right — both have been observed wrong within a week. The
   tool's job is to surface the disagreement so a human fetches the vendor page.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum

from .book import model_key
from .models import (
    STANDARD,
    ModelEntry,
    Price,
    PriceBook,
    UsagePrice,
    as_utc,
    effective_moment,
)
from .sources.base import SourceResult

# Sub-cent-per-million differences are rounding noise between a vendor's table
# and an aggregator's transcription, not a price change.
EPSILON = 1e-9

# Vendor pages outrank these when composing a book entry. Not because the
# aggregators are bad, but because neither is the primary document: Simon's
# feed is a hand-maintained mirror, and OpenRouter prices its own routing,
# which can legitimately diverge from what the model author bills directly.
# Members here widen conflict detection but never corroborate a write.
AGGREGATOR_SOURCES = frozenset({'llm-prices.com', 'openrouter'})


class Agreement(str, Enum):
    AGREE = 'agree'  # >= 2 sources, identical
    CONFLICT = 'conflict'  # >= 2 sources, different
    SINGLE = 'single'  # exactly 1 source


class Drift(str, Enum):
    SAME = 'same'
    CHANGED = 'changed'
    NEW = 'new'
    ANNOUNCED = 'announced'  # same rates, a new/changed not-yet-in-force one
    ABSENT = 'absent'  # in the book, no source mentions it this run


@dataclass(frozen=True)
class Verdict:
    model_id: str
    agreement: Agreement
    values: dict[str, Price]  # source name -> what it said

    @property
    def vendor(self) -> str | None:
        """The first-party host that priced this row, or None for aggregator-only.

        A verdict is one book ROW — one host's model — so at most one
        first-party source contributes to it. Finding it here is what lets the
        diff resolve the row when two hosts share a wire id.
        """
        for name in self.values:
            if name not in AGGREGATOR_SOURCES:
                return name
        return None

    @property
    def vendor_value(self) -> Price | None:
        vendor = self.vendor
        return self.values[vendor] if vendor is not None else None

    @property
    def best(self) -> Price:
        """The value to record: a vendor page if one saw it, else whatever did."""
        return self.vendor_value or next(iter(self.values.values()))

    @property
    def corroborated_by(self) -> list[str]:
        return sorted(self.values)


@dataclass(frozen=True)
class BookDelta:
    model_id: str
    drift: Drift
    old: Price | None
    new: Price | None
    verdict: Verdict | None


def _agree(a: Price, b: Price) -> bool:
    """Cross-source agreement: compare the scalar rates only.

    Lenient on the time-of-day variant: a source without a peak rate (every
    aggregator) is not disagreeing with the one vendor that publishes one —
    absence of a field the source doesn't model is not a conflict, exactly
    like the cache-write column.
    """

    def eq(x: float | None, y: float | None) -> bool:
        if x is None or y is None:
            # One source not publishing a cache rate is not a disagreement about
            # one — the aggregator has no cache-write field at all.
            return True
        return abs(x - y) < EPSILON

    return (
        eq(a.input, b.input)
        and eq(a.output, b.output)
        and eq(a.cache_read, b.cache_read)
        and eq(a.cache_write, b.cache_write)
    )


def _same(a: Price, b: Price) -> bool:
    """Book-diff equality: fully strict. Also the history-push test, because a
    row that is not the same as the incoming one is exactly the row that has to
    be remembered.

    Where `_agree` is lenient (cross-source), the book diff must be strict.
    `_agree` tolerates a field one source does not publish, because an
    aggregator with no cache column is not disagreeing with the vendor that has
    one. A book diff has no such excuse — both sides are supposed to carry every
    field, so:

    * "the vendor added a peak window" / "moved the window by an hour" is a fact
      change, or a window edit upstream would never reach the book;
    * "the vendor stopped publishing a cache rate" (Gemini's TTS rows dropped
      their caching row) is one too. Keeping the old figure silently charges a
      rate nobody publishes any more — and it is HIGHER than the input-rate
      fallback a missing cache rate gets, so the silence costs money.
    """
    if any(
        not _rate_eq(getattr(a, f), getattr(b, f))
        for f in ('input', 'output', 'cache_read', 'cache_write')
    ):
        return False
    # The prompt-size band is a rate fact like any other, so it takes part in
    # the history-push test: a band that appears, moves its threshold or is
    # withdrawn has to archive the outgoing row, and without this the whole
    # feature would be recorded and simultaneously invisible to the diff.
    # A published restriction is a rate fact like the band: adding, moving or
    # withdrawing it has to archive the outgoing row, or the book would record
    # a row whose published range silently changed.
    if (a.max_context or 0) != (b.max_context or 0):
        return False
    if (a.long_context is None) != (b.long_context is None):
        return False
    if (a.long_context_above or 0) != (b.long_context_above or 0):
        return False
    if a.long_context is not None and not _same(a.long_context, b.long_context):
        return False
    if (a.peak is None) != (b.peak is None):
        return False
    if a.peak is None:
        return True
    # Whole-model equality, not a hand-listed tuple of fields: `days` was
    # added to TimeWindow in 2026-09 and a field-by-field comparison would
    # have kept a weekday restriction out of the book by simply not looking
    # at it. Pydantic compares by value, so the next field is covered too.
    return _agree(a.peak, b.peak) and (a.peak_windows or []) == (b.peak_windows or [])


def _same_scheduled(a: Price, b: Price) -> bool:
    """Announcement equality, whole-row.

    A selected comparison rather than `a.scheduled == b.scheduled`, for the
    reason `_same` uses whole-model equality on the peak variant: `days` was
    added to `TimeWindow` in 2026-09 and a hand-listed tuple would have kept a
    weekday restriction out of the book by simply not looking at it. A future
    rate's own `scheduled` is dropped because announcements do not stack.
    """

    def rows(p: Price) -> list[dict]:
        return [r.model_dump(exclude={'scheduled'}) for r in (p.scheduled or [])]

    return rows(a) == rows(b)


def reconcile(results: list[SourceResult]) -> dict[str, Verdict]:
    """Group every source's output by the ROW it prices and classify agreement.

    A row is one host's model, not a model id: hosts resell the same
    open-weight model under the same wire id at different prices (Regolo and
    Inco both publish `deepseek-v4.1-flash`), so grouping by id would fold two
    vendors into one bogus "conflict" and let whichever source came first
    supply the value — the same collision the book's `<vendor>/<id>` key
    exists to stop. Verdict keys are therefore the book key for a first-party
    sighting, and the bare id for an aggregator-only one.

    An aggregator carries no host. Its sighting joins the host that published
    the id when exactly one did; when several hosts share the id it can
    corroborate none of them and stays an aggregator-only verdict of its own.
    """
    by_row: dict[tuple[str | None, str], dict[str, Price]] = {}
    hosts: dict[str, list[str]] = {}
    for res in results:
        # Gate on the TOKEN channel, not overall source health: a missing image
        # fee marks the source broken and must keep its exit-code weight, but it
        # says nothing about a token table that parsed cleanly. `tokens_ok` is
        # False for a parse that returned nothing or missed every sentinel, so
        # a rejected payload still cannot reach the diff.
        if not res.tokens_ok or res.source in AGGREGATOR_SOURCES:
            continue
        for model_id, price in res.prices.items():
            by_row.setdefault((res.source, model_id), {})[res.source] = price
            hosts.setdefault(model_id, []).append(res.source)
    for res in results:
        if not res.tokens_ok or res.source not in AGGREGATOR_SOURCES:
            continue
        for model_id, price in res.prices.items():
            owners = hosts.get(model_id, [])
            vendor = owners[0] if len(owners) == 1 else None
            by_row.setdefault((vendor, model_id), {})[res.source] = price

    verdicts: dict[str, Verdict] = {}
    for (vendor, model_id), values in by_row.items():
        if len(values) == 1:
            agreement = Agreement.SINGLE
        else:
            prices = list(values.values())
            agreement = (
                Agreement.AGREE
                if all(_agree(prices[0], p) for p in prices[1:])
                else Agreement.CONFLICT
            )
        key = model_key(vendor, model_id) if vendor else model_id
        verdicts[key] = Verdict(model_id, agreement, values)
    return verdicts


def diff_book(book: PriceBook, verdicts: dict[str, Verdict]) -> list[BookDelta]:
    """What would change if the verdicts were written into the book.

    Rows are resolved through `_row_key`, not looked up by bare id. Book keys
    have been `<vendor>/<id>` since 2026-12-02, and a flat `book.get(model_id)`
    silently stopped matching every one of them: the diff reported the entire
    book as unmentioned by any source while re-announcing every live row as
    new. A blind checker is worse than a noisy one — it reports a clean bill of
    health and a permanent rewrite at the same time, and neither is true.
    """
    deltas: list[BookDelta] = []
    matched: set[str] = set()
    for verdict in sorted(verdicts.values(), key=lambda v: (v.model_id, v.vendor or '')):
        # The verdict key is the book key for a host sighting and the bare id
        # for an aggregator-only one; ROW resolution always starts from the
        # wire id plus the host that priced it.
        model_id = verdict.model_id
        # An aggregator-only sighting carries no host, so it may resolve only
        # to an id that is unambiguous in the book.
        held_key, entry = _row_key(book.models, model_id, verdict.vendor)
        if held_key is not None:
            matched.add(held_key)
        old = entry.tiers.get(STANDARD) if entry else None
        new = verdict.best
        if old is None:
            deltas.append(BookDelta(model_id, Drift.NEW, None, new, verdict))
        elif not _same(old, new):
            deltas.append(BookDelta(model_id, Drift.CHANGED, old, new, verdict))
        elif not _same_scheduled(old, new):
            # The rate in force today did not move; the vendor published (or
            # withdrew, or re-dated) a later one. That is a fact worth writing
            # and reporting, and NOT a price change: making it a CHANGED row
            # would exit 1 on a watched model every day until the announced
            # date arrived, which is how you train yourself to dismiss the one
            # that matters.
            deltas.append(BookDelta(model_id, Drift.ANNOUNCED, old, new, verdict))
        else:
            deltas.append(BookDelta(model_id, Drift.SAME, old, new, verdict))

    for key, entry in sorted(book.models.items()):
        if key in matched:
            continue
        deltas.append(
            BookDelta(key, Drift.ABSENT, entry.tiers.get(STANDARD), None, None)
        )
    return deltas


def is_corroborated(delta: BookDelta) -> bool:
    """True when at least one FIRST-PARTY source saw this model.

    Aggregator-only rows are refused by default, and `o3` is why: the feed
    carries its pre-cut launch price of 10/40 while OpenAI's own page says 2/8.
    Writing that into the book would replace a loud absence (`get_price` returns
    None, caller must handle it) with a quiet 5x error. An unverified row is
    worse than a missing one precisely because nothing downstream can tell.
    """
    return delta.verdict is not None and delta.verdict.vendor_value is not None


def apply_deltas(
    book: PriceBook, deltas: list[BookDelta], updated_at: str
) -> PriceBook:
    """Return a NEW book with NEW/CHANGED deltas written in.

    ABSENT entries are left alone on purpose. A source failing to mention a model
    is not evidence the model was withdrawn — far more often the parser drifted,
    and silently dropping rows would turn one broken selector into a mass
    deletion of billing data.

    A CHANGED rate does not overwrite its predecessor: the outgoing row is
    pushed onto `ModelEntry.history[tier]` and the incoming one is stamped
    `effective_from=updated_at`. That is what lets a consumer price a past call
    at the rate it actually cost instead of at today's — without it, every
    vendor price move silently rewrites the whole billing history.

    An ANNOUNCED delta writes only the future row, and the rate in force keeps
    the date it was first observed on — restamping an unchanged rate would walk
    today's start date forward on every refresh, which is precisely the lie
    history exists to prevent.
    """
    models = dict(book.models)
    for d in deltas:
        if d.drift not in (Drift.NEW, Drift.CHANGED, Drift.ANNOUNCED):
            continue
        if d.new is None:
            continue
        vendor = _vendor_of(d)
        key = model_key(vendor, d.model_id)
        # A row already in the book under an OLDER spelling of its key keeps
        # that key. Re-keying it here would mint a duplicate row and orphan the
        # original, splitting its rate history across two entries — the one
        # outcome this module exists to prevent.
        held_key, existing = _row_key(models, d.model_id, vendor)
        if held_key is not None:
            key = held_key
        tiers = dict(existing.tiers) if existing else {}
        history = (
            {k: list(v) for k, v in existing.history.items()} if existing else {}
        )
        outgoing = tiers.get(STANDARD)
        if outgoing is not None and not _same(outgoing, d.new):
            history.setdefault(STANDARD, []).append(_plain(outgoing))
            stamp = updated_at
        else:
            stamp = outgoing.effective_from if outgoing is not None else updated_at
        tiers[STANDARD] = d.new.model_copy(update={'effective_from': stamp})
        models[key] = ModelEntry(
            id=d.model_id,
            vendor=vendor,
            tiers=tiers,
            context_window=existing.context_window if existing else None,
            sources=d.verdict.corroborated_by if d.verdict else [],
            note=existing.note if existing else None,
            history=history,
        )
    for model_id, entry in list(models.items()):
        models[model_id] = _promote_arrived(entry, updated_at)
    return PriceBook(updated_at=updated_at, models=models, usage_prices=book.usage_prices)


def usage_price_updates(
    book: PriceBook, results: list[SourceResult]
) -> dict[str, UsagePrice]:
    """Only first-party observations can update service/modality rate cards."""
    updates = {}
    for result in results:
        if not result.ok or result.source in AGGREGATOR_SOURCES:
            continue
        for key, card in result.usage_prices.items():
            if card.id != key or card.vendor != result.source or card.source_url != result.url:
                raise ValueError(f'{key}: usage price provenance does not match its source')
            old = book.usage_prices.get(key)
            if old is None or (old.rates, old.note, old.source_url) != (card.rates, card.note, card.source_url):
                updates[key] = card
    return updates


def apply_usage_prices(
    book: PriceBook, updates: dict[str, UsagePrice], updated_at: str
) -> PriceBook:
    """Keep absent cards and preserve superseded rates, like the token book."""
    cards = dict(book.usage_prices)
    for key, card in updates.items():
        old = cards.get(key)
        history = [] if old is None else [
            *old.history, old.model_copy(update={'history': []})
        ]
        cards[key] = card.model_copy(update={
            'effective_from': updated_at, 'history': history,
        })
    return book.model_copy(update={'updated_at': updated_at, 'usage_prices': cards})


def _row_key(
    models: dict[str, ModelEntry], model_id: str, vendor: str | None = None
) -> tuple[str | None, ModelEntry | None]:
    """The stored key and row for a model id, whichever shape the key has.

    Keys are `<vendor>/<id>` now, but a book written before that change still
    holds bare ids, and a row living under one spelling must be UPDATED rather
    than duplicated under the other. `vendor` narrows the search to one host:
    two vendors can publish the same id, and this helper is asked about one of
    them at a time.
    """
    entry = models.get(model_id)
    if entry is not None and (vendor is None or entry.vendor == vendor):
        return model_id, entry
    same = [(k, e) for k, e in models.items() if e.id == model_id]
    if vendor is None:
        return same[0] if len(same) == 1 else (None, None)
    exact = [(k, e) for k, e in same if e.vendor == vendor]
    if exact:
        return exact[0]
    # 'unknown' is a placeholder, not a host: a row that never established who
    # publishes it is promoted in place rather than duplicated beside itself.
    # Any OTHER vendor mismatch is two hosts selling the same model, and the
    # second one gets its own row — that is the whole point of the qualified
    # key, and quietly flipping the first row's vendor would be the old bug.
    if len(same) == 1 and same[0][1].vendor == 'unknown':
        return same[0]
    return None, None


def apply_tier_prices(
    book: PriceBook, results: list[SourceResult], updated_at: str
) -> PriceBook:
    """Merge premium-tier observations into `entry.tiers`, per (model, tier).

    Separate from `apply_deltas` on purpose: a Fast-only change must not appear
    as a Standard change, so the standard diff path stays exactly as it was and
    tier rows are reconciled here. A tier rate that moves is archived into
    `history[tier]` like any other rate, which is what lets a past fast call be
    priced at what it actually cost.

    Only a model the book already knows can gain a tier row: a tier price for
    an unknown id is a parser reading a table we do not track, not a new model.
    """
    models = dict(book.models)
    changed = False
    for result in results:
        # NOT gated on `result.ok`: a source can be partly broken — OpenAI's is
        # marked broken because its USAGE-price rows moved — while its token
        # tables parse perfectly. The parsed tier rows are their own evidence.
        vendor = None if result.source in AGGREGATOR_SOURCES else result.source
        for tier, rows in (result.tier_prices or {}).items():
            for model_id, price in rows.items():
                # Same row identity as the standard channel: the host that
                # published the tier names its row. Unqualified, a shared id
                # either attached the tier to the other host's row or skipped
                # it as ambiguous.
                key, entry = _row_key(models, model_id, vendor)
                if entry is None:
                    continue
                tiers = dict(entry.tiers)
                old = tiers.get(tier)
                if old is not None and _same(old, price):
                    continue
                history = {k: list(v) for k, v in entry.history.items()}
                if old is not None:
                    history.setdefault(tier, []).append(_plain(old))
                tiers[tier] = price.model_copy(update={'effective_from': updated_at})
                models[key] = entry.model_copy(
                    update={'tiers': tiers, 'history': history}
                )
                changed = True
    if not changed:
        return book
    return book.model_copy(update={'models': models, 'updated_at': updated_at})


def _plain(price: Price) -> Price:
    """The rate alone, with no announcements riding along.

    History records what a rate WAS. An announcement is a claim about a later
    date and gets recomputed from the page every refresh; copying one into a
    superseded row would resurrect it the day the vendor retracts it.
    """
    return price.model_copy(update={'scheduled': None})


def _promote_arrived(entry: ModelEntry, now: str | datetime) -> ModelEntry:
    """Fold an announced rate whose start date has arrived into `tiers`.

    Runs over EVERY model, not only the ones this run changed. A vendor page
    that keeps publishing 'through <date>' after that date has passed parses to
    exactly the row already in the book, so no delta is raised and nothing
    would ever move it — the book would go on quoting a discount that ended,
    and `at=None` callers pay a rate nobody is charging any more. (`price_at`
    is correct throughout: the announced row is dated, so any query on or after
    that date already picks it. This is the `at=None` half.)

    The promoted row keeps its PUBLISHED start date rather than `today` — the
    one place in this book where `effective_from` is a vendor date instead of a
    first-observed one, because here the vendor said it out loud.
    """
    moment = as_utc(now) if isinstance(now, datetime) else effective_moment(now)
    if moment is None:
        return entry
    tiers = dict(entry.tiers)
    history = {k: list(v) for k, v in entry.history.items()}
    changed = False
    # EVERY tier, not just standard: the ultrafast row is promoted on the same
    # schedule and would otherwise stay promotional for at=None callers for
    # ever, quoting a 3x rate the vendor has already doubled.
    for name, price in entry.tiers.items():
        if not price.scheduled:
            continue
        arrived = [
            p
            for p in price.scheduled
            if effective_moment(p.effective_from) is not None
            and effective_moment(p.effective_from) <= moment
        ]
        if not arrived:
            continue
        winner = max(arrived, key=lambda p: effective_moment(p.effective_from))
        remaining = [p for p in price.scheduled if p is not winner]
        promoted = winner.model_copy(update={'scheduled': remaining or None})
        if not _same(price, promoted):
            history.setdefault(name, []).append(_plain(price))
        tiers[name] = promoted
        changed = True
    return (
        entry.model_copy(update={'tiers': tiers, 'history': history})
        if changed else entry
    )


def _rate_eq(x: float | None, y: float | None) -> bool:
    """Strict on presence, tolerant on float noise: `None` and a number are
    different facts, 0.075 and 0.07500000000001 are the same one."""
    if x is None or y is None:
        return x is y
    return abs(x - y) < EPSILON


def _vendor_of(delta: BookDelta) -> str:
    # `'unknown'` is the placeholder host for an aggregator-only sighting; it
    # matches no stored row, and `_row_key` resolves those by unambiguous id.
    return (delta.verdict.vendor if delta.verdict is not None else None) or 'unknown'
