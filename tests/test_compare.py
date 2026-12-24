"""Reconciliation is pure, so it gets tested with hand-built inputs.

Every case here is a real incident from the week this tool was written, not an
invented scenario. That is deliberate: these are the failures it exists to
catch, so they are the ones that must not regress.
"""

from datetime import UTC, datetime

from llm_price_tracker.compare import (
    Agreement,
    Drift,
    apply_deltas,
    apply_tier_prices,
    diff_book,
    is_corroborated,
    reconcile,
)
from llm_price_tracker.models import STANDARD, ModelEntry, Price, PriceBook, TimeWindow
from llm_price_tracker.sources.base import SourceResult


def _day(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


def _res(source: str, prices: dict[str, Price], ok: bool = True) -> SourceResult:
    return SourceResult(source, f'https://{source}/', ok, prices, tokens_ok=ok)


def test_two_sources_agreeing_is_corroboration():
    p = Price(input=1.0, output=2.0)
    verdicts = reconcile(
        [_res('openai', {'gpt-x': p}), _res('llm-prices.com', {'gpt-x': p})]
    )
    assert verdicts['openai/gpt-x'].agreement is Agreement.AGREE
    assert verdicts['openai/gpt-x'].corroborated_by == ['llm-prices.com', 'openai']


def test_stale_aggregator_row_is_a_conflict_not_a_silent_overwrite():
    """o3: OpenAI's page says 2/8, the feed carries its pre-cut 10/40."""
    verdicts = reconcile(
        [
            _res('openai', {'o3': Price(input=2.0, output=8.0)}),
            _res('llm-prices.com', {'o3': Price(input=10.0, output=40.0)}),
        ]
    )
    v = verdicts['openai/o3']
    assert v.agreement is Agreement.CONFLICT
    # The vendor page wins when a value has to be chosen.
    assert v.best.input == 2.0


def test_cache_only_disagreement_still_counts_as_conflict():
    """deepseek-v4-flash: input and output agree exactly, cache is 10x apart.

    Comparing only input/output would call this agreement and hide a real error.
    """
    verdicts = reconcile(
        [
            _res('deepseek', {'d': Price(input=0.14, output=0.28, cache_read=0.0028)}),
            _res(
                'llm-prices.com',
                {'d': Price(input=0.14, output=0.28, cache_read=0.028)},
            ),
        ]
    )
    assert verdicts['deepseek/d'].agreement is Agreement.CONFLICT


def test_missing_field_is_not_a_disagreement():
    """The aggregator has no cache-WRITE field at all. Absence != conflict."""
    verdicts = reconcile(
        [
            _res('openai', {'g': Price(input=1.0, output=2.0, cache_write=1.25)}),
            _res('llm-prices.com', {'g': Price(input=1.0, output=2.0)}),
        ]
    )
    assert verdicts['openai/g'].agreement is Agreement.AGREE


def test_single_source_is_flagged_not_silently_trusted():
    verdicts = reconcile(
        [_res('llm-prices.com', {'mistral-x': Price(input=1.0, output=2.0)})]
    )
    assert verdicts['mistral-x'].agreement is Agreement.SINGLE


def test_broken_source_contributes_nothing():
    verdicts = reconcile(
        [
            _res('openai', {'a': Price(input=1.0, output=2.0)}),
            SourceResult(
                'google',
                'https://g/',
                False,
                {},
                'page structure changed',
                tokens_ok=False,
            ),
        ]
    )
    assert set(verdicts) == {'openai/a'}


def test_aggregator_only_model_is_not_corroborated():
    verdicts = reconcile([_res('llm-prices.com', {'x': Price(input=1.0, output=2.0)})])
    deltas = diff_book(PriceBook(updated_at='2026-01-01'), verdicts)
    assert [is_corroborated(d) for d in deltas] == [False]


def test_vendor_seen_model_is_corroborated_even_alone():
    """One first-party page is enough. It is the primary document."""
    verdicts = reconcile([_res('deepseek', {'x': Price(input=1.0, output=2.0)})])
    deltas = diff_book(PriceBook(updated_at='2026-01-01'), verdicts)
    assert [is_corroborated(d) for d in deltas] == [True]


def _book(model_id: str, price: Price, vendor: str = 'openai') -> PriceBook:
    """A one-row book.

    The vendor has to match the source the test reconciles against: book keys
    are `<vendor>/<id>` now, and a row and a delta from different hosts are
    genuinely two rows rather than one row changing hands.
    """
    return PriceBook(
        updated_at='2026-01-01',
        models={
            model_id: ModelEntry(id=model_id, vendor=vendor, tiers={STANDARD: price})
        },
    )


def test_price_cut_shows_as_changed():
    """GPT-5.6 Luna's 5x cut — the change this tool exists to notice."""
    book = _book('gpt-5.6-luna', Price(input=1.0, output=6.0))
    verdicts = reconcile(
        [_res('openai', {'gpt-5.6-luna': Price(input=0.2, output=1.2)})]
    )
    (delta,) = diff_book(book, verdicts)
    assert delta.drift is Drift.CHANGED
    assert delta.old.input == 1.0 and delta.new.input == 0.2


def test_unchanged_price_is_not_drift():
    p = Price(input=1.0, output=6.0)
    book = _book('m', p)
    (delta,) = diff_book(book, reconcile([_res('openai', {'m': p})]))
    assert delta.drift is Drift.SAME


def test_qualified_row_is_compared_not_re_announced():
    """Regression: the 2026-12-02 re-key to `<vendor>/<id>` left `diff_book`
    looking rows up by bare id. Every qualified row then read as ABSENT and
    every live one as NEW — a blind checker that is loud about the wrong thing.
    """
    p = Price(input=1.0, output=6.0)
    book = PriceBook(
        updated_at='2026-01-01',
        models={'openai/m': ModelEntry(id='m', vendor='openai', tiers={STANDARD: p})},
    )
    (delta,) = diff_book(book, reconcile([_res('openai', {'m': p})]))
    assert delta.drift is Drift.SAME


def test_qualified_row_change_is_changed_not_new():
    book = PriceBook(
        updated_at='2026-01-01',
        models={
            'google/m': ModelEntry(
                id='m', vendor='google', tiers={STANDARD: Price(input=1.0, output=6.0)}
            )
        },
    )
    verdicts = reconcile([_res('google', {'m': Price(input=0.5, output=3.0)})])
    (delta,) = diff_book(book, verdicts)
    assert delta.drift is Drift.CHANGED
    assert delta.old.input == 1.0 and delta.new.input == 0.5


def test_aggregator_only_sighting_resolves_a_single_qualified_row():
    """No host on the sighting, one row on that id: it is still that row."""
    p = Price(input=1.0, output=6.0)
    book = PriceBook(
        updated_at='2026-01-01',
        models={'openai/m': ModelEntry(id='m', vendor='openai', tiers={STANDARD: p})},
    )
    (delta,) = diff_book(book, reconcile([_res('llm-prices.com', {'m': p})]))
    assert delta.drift is Drift.SAME


def test_model_no_source_mentioned_is_absent_and_never_deleted():
    """A drifted parser must not silently delete billing data."""
    book = _book('m', Price(input=1.0, output=6.0))
    deltas = diff_book(book, {})
    assert [d.drift for d in deltas] == [Drift.ABSENT]

    after = apply_deltas(book, deltas, updated_at='2026-02-02')
    assert 'm' in after.models
    assert after.models['m'].tiers[STANDARD].input == 1.0


def test_apply_writes_new_and_changed_only():
    book = _book('old', Price(input=1.0, output=2.0))
    verdicts = reconcile(
        [
            _res(
                'openai',
                {
                    'old': Price(input=9.0, output=9.0),
                    'fresh': Price(input=1.0, output=1.0),
                },
            ),
        ]
    )
    after = apply_deltas(book, diff_book(book, verdicts), updated_at='2026-02-02')
    assert after.updated_at == '2026-02-02'
    assert after.models['old'].tiers[STANDARD].input == 9.0
    # A NEW row is keyed `<vendor>/<id>`: the id alone no longer identifies a
    # price, since two hosts may publish the same one.
    assert after.models['openai/fresh'].vendor == 'openai'
    assert after.models['openai/fresh'].sources == ['openai']


def test_two_aggregators_agreeing_still_do_not_corroborate():
    """OpenRouter and the feed can echo the same stale or routing-margin price.

    Agreement between two non-primary documents is not vendor confirmation —
    only a first-party page unlocks a write.
    """
    p = Price(input=10.0, output=40.0)
    verdicts = reconcile(
        [_res('llm-prices.com', {'o3': p}), _res('openrouter', {'o3': p})]
    )
    assert verdicts['o3'].agreement is Agreement.AGREE
    deltas = diff_book(PriceBook(updated_at='2026-01-01'), verdicts)
    assert [is_corroborated(d) for d in deltas] == [False]


# --------------------------------------------------------------------------- #
# Time-of-day variant. Cross-source comparison is lenient (an aggregator
# without a peak field is not disagreeing); the book diff is strict (a vendor
# adding or moving the window is a fact change that must reach the book).
# --------------------------------------------------------------------------- #
def _peak_price(input_: float, window: str = '01:00-04:00') -> Price:
    start, end = window.split('-')
    return Price(
        input=input_,
        output=input_,
        peak=Price(input=input_ * 2, output=input_ * 2),
        peak_windows=[TimeWindow(start=start, end=end)],
    )


def test_vendor_peak_vs_aggregator_without_peak_is_agreement_not_conflict():
    verdicts = reconcile(
        [
            _res('deepseek', {'d': _peak_price(0.22)}),
            _res('openrouter', {'d': Price(input=0.22, output=0.22)}),
        ]
    )
    assert verdicts['deepseek/d'].agreement is Agreement.AGREE


def test_book_without_peak_vs_vendor_with_peak_is_changed():
    """The vendor added a peak policy. The book must learn about it even
    though the scalar (off-peak) rate did not move."""
    book = _book('d', Price(input=0.22, output=0.22), vendor='deepseek')
    verdicts = reconcile([_res('deepseek', {'d': _peak_price(0.22)})])
    (delta,) = diff_book(book, verdicts)
    assert delta.drift is Drift.CHANGED


def test_window_move_is_changed_even_if_rates_are_identical():
    book = _book('d', _peak_price(0.22), vendor='deepseek')
    verdicts = reconcile(
        [_res('deepseek', {'d': _peak_price(0.22, window='02:00-05:00')})]
    )
    (delta,) = diff_book(book, verdicts)
    assert delta.drift is Drift.CHANGED


def test_a_weekday_restriction_appearing_is_changed():
    """The book diff compares whole TimeWindows, not a hand-listed tuple of
    their fields — otherwise DeepSeek's Monday-Friday qualifier would have
    stayed out of the book by simply never being looked at."""
    book = _book('d', _peak_price(0.22), vendor='deepseek')
    restricted = _peak_price(0.22)
    restricted.peak_windows[0].days = [1, 2, 3, 4, 5]
    verdicts = reconcile([_res('deepseek', {'d': restricted})])
    (delta,) = diff_book(book, verdicts)
    assert delta.drift is Drift.CHANGED


def test_identical_peak_policy_is_not_drift():
    p = _peak_price(0.22)
    book = _book('d', p, vendor='deepseek')
    (delta,) = diff_book(book, reconcile([_res('deepseek', {'d': p})]))
    assert delta.drift is Drift.SAME


# --------------------------------------------------------------------------- #
# Rate history: a refresh must not overwrite what a call used to cost.
# --------------------------------------------------------------------------- #


def test_changed_rate_pushes_the_old_row_into_history():
    book = _book('old', Price(input=1.0, output=2.0))
    verdicts = reconcile([_res('openai', {'old': Price(input=9.0, output=9.0)})])
    after = apply_deltas(book, diff_book(book, verdicts), updated_at='2026-02-02')

    entry = after.models['old']
    assert entry.tiers[STANDARD].input == 9.0
    assert entry.tiers[STANDARD].effective_from == '2026-02-02'
    assert [p.input for p in entry.history[STANDARD]] == [1.0]
    # The superseded row keeps whatever stamp it had — None here, because it
    # predates history tracking, which sorts it first in rate_history().
    assert entry.history[STANDARD][0].effective_from is None
    assert [p.input for p in entry.rate_history()] == [1.0, 9.0]


def test_a_new_model_is_stamped_but_gets_no_history():
    book = _book('old', Price(input=1.0, output=2.0))
    verdicts = reconcile([_res('openai', {'fresh': Price(input=3.0, output=4.0)})])
    after = apply_deltas(book, diff_book(book, verdicts), updated_at='2026-02-02')

    entry = after.models['openai/fresh']
    assert entry.tiers[STANDARD].effective_from == '2026-02-02'
    assert entry.history == {}


def test_restamping_the_same_rate_does_not_duplicate_history():
    """Idempotence: a refresh that reconfirms today's price must not grow the
    history by a row every time it runs."""
    book = _book('m', Price(input=1.0, output=2.0))
    verdicts = reconcile([_res('openai', {'m': Price(input=9.0, output=9.0)})])
    once = apply_deltas(book, diff_book(book, verdicts), updated_at='2026-02-02')
    twice = apply_deltas(once, diff_book(once, verdicts), updated_at='2026-02-03')

    assert [p.input for p in twice.models['m'].history[STANDARD]] == [1.0]
    assert twice.models['m'].tiers[STANDARD].effective_from == '2026-02-02'


def test_history_accumulates_across_successive_cuts():
    book = _book('m', Price(input=5.0, output=30.0))
    after = book
    for date, rate in (('2026-02-02', 3.0), ('2026-03-03', 1.0)):
        verdicts = reconcile(
            [_res('openai', {'m': Price(input=rate, output=rate * 6)})]
        )
        after = apply_deltas(after, diff_book(after, verdicts), updated_at=date)

    assert [p.input for p in after.models['m'].rate_history()] == [5.0, 3.0, 1.0]
    assert [p.effective_from for p in after.models['m'].rate_history()] == [
        None,
        '2026-02-02',
        '2026-03-03',
    ]


# --------------------------------------------------------------------------- #
# Announced rates: a vendor publishing the change BEFORE it happens.
# --------------------------------------------------------------------------- #
ANNEX = Price(input=4.0, output=20.0, cache_read=0.20, effective_from='2026-12-01')


def test_an_announcement_alone_is_not_a_price_change():
    """The rate in force did not move, so this must not alert: a watched model
    exiting 1 every day for six weeks because Google dated its promo is how you
    learn to dismiss the one that matters. It is still a fact worth writing."""
    book = _book('m', Price(input=2.0, output=10.0, effective_from='2026-10-16'), vendor='google')
    verdicts = reconcile(
        [_res('google', {'m': Price(input=2.0, output=10.0, scheduled=[ANNEX])})]
    )
    deltas = diff_book(book, verdicts)
    assert deltas[0].drift is Drift.ANNOUNCED

    entry = apply_deltas(book, deltas, updated_at='2026-10-19').models['m']
    assert entry.tiers[STANDARD].input == 2.0
    # Unchanged rates keep the date they were first observed on — restamping
    # would walk today's start date forward on every refresh.
    assert entry.tiers[STANDARD].effective_from == '2026-10-16'
    assert entry.history == {}
    assert [p.effective_from for p in entry.tiers[STANDARD].scheduled] == ['2026-12-01']


def test_the_same_page_parsed_twice_is_not_drift():
    book = _book('m', Price(input=2.0, output=10.0, scheduled=[ANNEX]), vendor='google')
    verdicts = reconcile(
        [_res('google', {'m': Price(input=2.0, output=10.0, scheduled=[ANNEX])})]
    )
    assert diff_book(book, verdicts)[0].drift is Drift.SAME


def test_an_announced_rate_arriving_becomes_the_rate_in_force():
    """The page that keeps publishing 'through November 30' after that date has
    passed parses to the row already in the book, so no delta fires and nothing
    would ever move it. `at=None` callers would go on paying a discount that
    ended."""
    book = _book(
        'm',
        Price(input=2.0, output=10.0, effective_from='2026-10-16', scheduled=[ANNEX]),
        vendor='google',
    )
    # price_at was ALREADY right for a dated query: the announced row is dated,
    # so the date comparison picks it. This pass is the `at=None` half.
    assert book.models['m'].price_at(_day('2026-12-05')).input == 4.0

    verdicts = reconcile(
        [_res('google', {'m': Price(input=2.0, output=10.0, scheduled=[ANNEX])})]
    )
    deltas = diff_book(book, verdicts)
    assert deltas[0].drift is Drift.SAME

    entry = apply_deltas(book, deltas, updated_at='2026-12-05').models['m']
    assert entry.tiers[STANDARD].input == 4.0
    # The vendor's own date, not the day we noticed: this is the one place a
    # stamp is published rather than first-observed.
    assert entry.tiers[STANDARD].effective_from == '2026-12-01'
    assert entry.tiers[STANDARD].scheduled is None
    assert [p.input for p in entry.history[STANDARD]] == [2.0]
    # The superseded row is a rate, not a claim about a later one.
    assert entry.history[STANDARD][0].scheduled is None


def test_a_cache_rate_the_vendor_stopped_publishing_is_changed():
    """Gemini's TTS rows lost their context-caching row from the page. The book
    diff used to be lenient about that ('one source not publishing a cache rate
    is not a disagreement'), which is right for CROSS-SOURCE comparison and
    wrong for the book: keeping the retired figure charges a rate nobody
    publishes any more, and it is higher than the input-rate fallback a missing
    cache rate gets, so the silence costs money.

    And it must classify as CHANGED, not ANNOUNCED — the delta that carries an
    announcement must not smuggle a rate change in under a `no alert` label.
    """
    book = _book('tts', Price(input=0.5, output=9.0, cache_read=0.125), vendor='google')
    verdicts = reconcile([_res('google', {'tts': Price(input=0.5, output=9.0)})])
    deltas = diff_book(book, verdicts)
    assert deltas[0].drift is Drift.CHANGED

    entry = apply_deltas(book, deltas, updated_at='2026-10-19').models['tts']
    assert entry.tiers[STANDARD].cache_read is None
    assert [p.cache_read for p in entry.history[STANDARD]] == [0.125]


def test_a_band_appearing_on_an_unchanged_rate_is_changed_and_archived():
    """The prompt-size surcharge is a rate fact, so it participates in the
    history push: a band that arrives, moves its threshold or is withdrawn has
    to archive the outgoing row. Without that, the first enrichment would
    record a band and produce no diff at all."""
    base = Price(
        input=0.1, output=0.5, cache_read=0.01, cache_write=0.125,
        effective_from='2026-10-16',
    )
    book = _book('haiku', base, vendor='anthropic')
    banded = base.model_copy(
        update={
            'long_context_above': 100_000,
            'long_context': Price(
                input=0.5, output=2.5, cache_read=0.05, cache_write=0.625
            ),
        }
    )
    verdicts = reconcile([_res('anthropic', {'haiku': banded})])
    deltas = diff_book(book, verdicts)
    assert deltas[0].drift is Drift.CHANGED

    entry = apply_deltas(book, deltas, updated_at='2026-11-09').models['haiku']
    assert entry.standard.long_context_above == 100_000
    assert entry.standard.long_context.input == 0.5
    # The predecessor is the bandless row that was in force before we looked,
    # dated as it was rather than as of the enrichment.
    assert [p.long_context for p in entry.history[STANDARD]] == [None]
    assert entry.history[STANDARD][0].effective_from == '2026-10-16'


def test_a_band_first_observed_today_leaves_its_predecessor_bandless():
    """The known limitation of first-observed dating, pinned so a later fix
    cannot quietly invent a start date: enrichment archives the bandless row,
    and a lookup before it still prices a large prompt at the cheap rate."""
    base = Price(
        input=0.1, output=0.5, cache_read=0.01, cache_write=0.125,
        effective_from='2026-10-16',
    )
    book = _book('haiku', base, vendor='anthropic')
    banded = base.model_copy(
        update={
            'long_context_above': 100_000,
            'long_context': Price(input=0.5, output=2.5, cache_read=0.05),
        }
    )
    entry = apply_deltas(
        book,
        diff_book(book, reconcile([_res('anthropic', {'haiku': banded})])),
        updated_at='2026-11-09',
    ).models['haiku']
    before = entry.price_at(_day('2026-10-20'))
    after = entry.price_at(_day('2026-11-10'))
    assert before.long_context is None
    assert after.long_context is not None
    assert after.long_context_above == 100_000


def test_a_band_only_edit_moves_the_threshold_without_touching_the_rates():
    band = Price(input=0.5, output=2.5)
    current = Price(
        input=0.1, output=0.5, long_context_above=100_000, long_context=band
    )
    book = _book('haiku', current, vendor='anthropic')
    moved = current.model_copy(update={'long_context_above': 200_000})
    verdicts = reconcile([_res('anthropic', {'haiku': moved})])
    deltas = diff_book(book, verdicts)
    assert deltas[0].drift is Drift.CHANGED
    entry = apply_deltas(book, deltas, updated_at='2026-11-09').models['haiku']
    assert entry.standard.long_context_above == 200_000
    assert [p.long_context_above for p in entry.history[STANDARD]] == [100_000]


def test_a_withdrawn_band_is_changed_and_the_surcharge_disappears():
    current = Price(
        input=0.1, output=0.5,
        long_context_above=100_000, long_context=Price(input=0.5, output=2.5),
    )
    book = _book('haiku', current, vendor='anthropic')
    verdicts = reconcile([_res('anthropic', {'haiku': Price(input=0.1, output=0.5)})])
    deltas = diff_book(book, verdicts)
    assert deltas[0].drift is Drift.CHANGED
    entry = apply_deltas(book, deltas, updated_at='2026-11-09').models['haiku']
    assert entry.standard.long_context is None
    assert entry.standard.long_context_above is None
    assert [p.long_context is not None for p in entry.history[STANDARD]] == [True]


def test_a_retracted_announcement_does_not_survive_a_refresh():
    """Anthropic cancelled Sonnet 5's scheduled increase outright — the page
    says so in as many words. Announcements are recomputed from the page every
    run, so a withdrawn one disappears instead of predicting a phantom price."""
    book = _book(
        'm',
        Price(input=2.0, output=10.0, effective_from='2026-10-16', scheduled=[ANNEX]),
        vendor='google',
    )
    verdicts = reconcile([_res('google', {'m': Price(input=2.0, output=10.0)})])
    entry = apply_deltas(
        book, diff_book(book, verdicts), updated_at='2026-10-20'
    ).models['m']

    assert entry.tiers[STANDARD].scheduled is None
    assert [p.input for p in entry.rate_history()] == [2.0]


def test_a_second_vendor_gets_its_own_row_instead_of_taking_the_first():
    """The refresh half of the collision: Inco must not inherit Regolo's row.

    An id-only merge found the existing row, rewrote its `vendor`, and the first
    host's rate was gone. With qualified keys the incoming vendor is a different
    row and the incumbent keeps both its key and its price.
    """
    book = _book(
        'deepseek-v4.1-flash', Price(input=0.495, output=1.98), vendor='regolo'
    )
    verdicts = reconcile(
        [_res('inco', {'deepseek-v4.1-flash': Price(input=0.30, output=1.20)})]
    )
    after = apply_deltas(
        book, diff_book(book, verdicts), updated_at='2026-12-02'
    )

    assert after.models['deepseek-v4.1-flash'].vendor == 'regolo'
    assert after.models['deepseek-v4.1-flash'].standard.input == 0.495
    assert after.models['inco/deepseek-v4.1-flash'].vendor == 'inco'
    assert after.models['inco/deepseek-v4.1-flash'].standard.input == 0.30


def test_two_hosts_publishing_one_id_get_their_own_verdicts():
    """Regolo and Inco both sell `deepseek-v4.1-flash`, at different prices.

    The id is not the row: grouping by id made a host-vs-host pair a
    "conflict", let source order pick which host's price was recorded, and
    left the other host's book row matching nothing.
    """
    verdicts = reconcile(
        [
            _res('regolo', {'deepseek-v4.1-flash': Price(input=0.495, output=1.98)}),
            _res('inco', {'deepseek-v4.1-flash': Price(input=0.30, output=1.20)}),
        ]
    )

    assert set(verdicts) == {
        'regolo/deepseek-v4.1-flash',
        'inco/deepseek-v4.1-flash',
    }
    assert verdicts['regolo/deepseek-v4.1-flash'].agreement is Agreement.SINGLE
    assert verdicts['inco/deepseek-v4.1-flash'].agreement is Agreement.SINGLE
    assert verdicts['inco/deepseek-v4.1-flash'].best.input == 0.30


def test_an_aggregator_cannot_corroborate_a_shared_id():
    """One wire id, two hosts: an aggregator's figure names neither host."""
    verdicts = reconcile(
        [
            _res('regolo', {'x': Price(input=0.5, output=2.0)}),
            _res('inco', {'x': Price(input=0.3, output=1.2)}),
            _res('openrouter', {'x': Price(input=0.13, output=0.59)}),
        ]
    )

    assert verdicts['regolo/x'].agreement is Agreement.SINGLE
    assert verdicts['inco/x'].agreement is Agreement.SINGLE
    assert verdicts['x'].agreement is Agreement.SINGLE
    assert verdicts['x'].corroborated_by == ['openrouter']


def test_diff_resolves_each_host_when_two_share_an_id():
    book = PriceBook(
        updated_at='2026-01-01',
        models={
            'regolo/x': ModelEntry(
                id='x', vendor='regolo', tiers={STANDARD: Price(input=0.5, output=2.0)}
            )
        },
    )
    verdicts = reconcile(
        [
            _res('regolo', {'x': Price(input=0.5, output=2.0)}),
            _res('inco', {'x': Price(input=0.3, output=1.2)}),
        ]
    )

    deltas = diff_book(book, verdicts)
    by_host = {d.verdict.vendor: d for d in deltas if d.verdict is not None}
    assert by_host['regolo'].drift is Drift.SAME
    assert by_host['inco'].drift is Drift.NEW

    after = apply_deltas(book, deltas, updated_at='2026-12-24')
    assert after.models['regolo/x'].standard.input == 0.5
    assert after.models['inco/x'].standard.input == 0.3


def test_a_tier_observation_lands_on_the_observing_hosts_row():
    """A tier is the observing host's fact. With two rows sharing an id an
    unqualified `_row_key` skipped it; with only another host's row in the
    book it attached the tier to that host."""
    tier = {'fast': {'m': Price(input=2.0, output=4.0)}}
    result = SourceResult('openai', 'https://openai.test/', True, tier_prices=tier, tokens_ok=True)
    book = PriceBook(updated_at='2026-01-01', models={
        'openai/m': ModelEntry(id='m', vendor='openai', tiers={STANDARD: Price(input=1.0, output=2.0)}),
        'zai/m': ModelEntry(id='m', vendor='zai', tiers={STANDARD: Price(input=9.0, output=9.0)}),
    })

    after = apply_tier_prices(book, [result], updated_at='2026-12-24')
    assert 'fast' in after.models['openai/m'].tiers
    assert 'fast' not in after.models['zai/m'].tiers

    only_other = PriceBook(updated_at='2026-01-01', models={
        'zai/m': ModelEntry(id='m', vendor='zai', tiers={STANDARD: Price(input=9.0, output=9.0)}),
    })
    stayed = apply_tier_prices(only_other, [result], updated_at='2026-12-24')
    assert 'fast' not in stayed.models['zai/m'].tiers
