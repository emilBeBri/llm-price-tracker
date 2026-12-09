from types import SimpleNamespace

from llm_price_tracker.book import load_book
from llm_price_tracker.sources import SOURCES
from llm_price_tracker.sources.vendors import MistralSource

# The pricing page: display names that LINK to a docs page, and rates whose unit
# is written out. Nothing here carries an API id — that is the point.
MISTRAL_MD = '''# Pricing

## Generalist models

| Model | Input | Cached input | Output |
| --- | --- | --- | --- |
| [Z.ai GLM 5.3 Flash](/llms/models/zai-glm-5-3-flash/llms.txt) | $0.15 (0.1275€) /M Tokens | $0.03 (0.0255€) /M Tokens | $0.5 (0.425€) /M Tokens |
| [Mistral Small 4](/llms/models/mistral-small-4-0-26-03/llms.txt) | $0.15 (0.1275€) /M Tokens | - | $0.6 (0.51€) /M Tokens |
| [Mistral Large 4](/llms/models/mistral-large-4-0/llms.txt) | $0.7 (0.595€) /M Tokens | $0.07 (0.0595€) /M Tokens | $2.1 (1.785€) /M Tokens |
| [Ministral 3 (14B)](/llms/models/ministral-3-14b-25-12/llms.txt) | $0.2 (0.17€) /M Tokens | - | $0.2 (0.17€) /M Tokens |
| [Ministral 3 (8B)](/llms/models/ministral-3-8b-25-12/llms.txt) | $0.15 (0.1275€) /M Tokens | - | $0.15 (0.1275€) /M Tokens |
| [Ministral 3 (3B)](/llms/models/ministral-3-3b-25-12/llms.txt) | $0.1 (0.085€) /M Tokens | - | $0.1 (0.085€) /M Tokens |
| [Mistral 7B](/llms/models/mistral-7b/llms.txt) | $0.25 (0.2€) | - | $0.25 (0.2€) |

## Audio models

| Model | Input | Cached input | Output |
| --- | --- | --- | --- |
| [Voxtral Small](/llms/models/voxtral-small-25-07/llms.txt) | $0.004 (0.0034€) /Min | - | - |
'''

# The companion index: slug -> the backticked API id, when a model has one.
# Two duplicate entries are deliberate, in both directions.
MISTRAL_INDEX = '''# Models

- [Mistral Large 4](/llms/models/mistral-large-4-0/llms.txt) (v26.10 · `mistral-large-4` · 1M context): flagship.
- [Mistral Small 4](/llms/models/mistral-small-4-0-26-03/llms.txt) (v26.03 · `mistral-small-2603` · 128K context): small.
- [Ministral 3 (14B)](/llms/models/ministral-3-14b-25-12/llms.txt) (v25.12 · `ministral-14b-2512` · 128K context): mid.
- [Ministral 3 (8B)](/llms/models/ministral-3-8b-25-12/llms.txt) (v25.12 · `ministral-8b-2512` · 128K context): small.
- [Ministral 3 (3B)](/llms/models/ministral-3-3b-25-12/llms.txt): listed without metadata first.
- [Ministral 3 (3B)](/llms/models/ministral-3-3b-25-12/llms.txt) (v25.12 · `ministral-3b-2512` · 128K context): and then with it.
- [Mistral Large 4](/llms/models/mistral-large-4-0/llms.txt): listed again with no metadata.
- [Mistral 7B](/llms/models/mistral-7b/llms.txt): no API id published.
'''

EXPECTED = {
    'mistral-large-4',
    'mistral-small-2603',
    'ministral-14b-2512',
    'ministral-8b-2512',
    'ministral-3b-2512',
}


class _Client:
    """Two-document client: every URL must be declared, or the request fails."""

    def __init__(self, pages, boom=()):
        self._pages = pages
        self._boom = set(boom)

    def get(self, url, headers=None):
        if url in self._boom:
            raise RuntimeError('connection reset')
        return SimpleNamespace(
            text=self._pages[url], raise_for_status=lambda: None
        )


def test_mistral_reads_owned_token_rates_through_the_index_join():
    prices = MistralSource().parse(MISTRAL_MD, MISTRAL_INDEX)

    assert set(prices) == EXPECTED
    large = prices['mistral-large-4']
    assert (large.input, large.output, large.cache_read) == (0.7, 2.1, 0.07)
    small = prices['mistral-small-2603']
    assert (small.input, small.output, small.cache_read) == (0.15, 0.6, None)


def test_a_per_minute_row_is_not_booked_as_a_token_rate():
    """Voxtral's row is PRESENT in the fixture and must not appear in the
    result — otherwise this asserts nothing about unit handling."""
    prices = MistralSource().parse(MISTRAL_MD, MISTRAL_INDEX)

    assert 'Voxtral Small' in MISTRAL_MD
    assert '/Min' in MISTRAL_MD
    assert not [mid for mid in prices if 'voxtral' in mid]


def test_a_rate_without_a_token_unit_is_unreadable_not_guessed():
    prices = MistralSource().parse(MISTRAL_MD, MISTRAL_INDEX)
    assert 'mistral-7b' not in prices


def test_another_hosts_row_is_skipped_even_though_the_table_lists_it():
    prices = MistralSource().parse(MISTRAL_MD, MISTRAL_INDEX)
    assert not [mid for mid in prices if mid.startswith('zai-')]


def test_an_entry_without_ids_never_erases_one_that_has_them():
    """Both directions: a bare duplicate after a good entry, and a bare entry
    before one. The second is why the mapping uses setdefault on non-empty
    ids rather than assignment."""
    prices = MistralSource().parse(MISTRAL_MD, MISTRAL_INDEX)
    assert 'mistral-large-4' in prices
    assert 'ministral-3b-2512' in prices


def test_without_the_index_nothing_is_authorized():
    assert MistralSource().parse(MISTRAL_MD) == {}


def test_fetch_requests_both_documents_and_reports_the_rows():
    source = MistralSource()
    client = _Client({source.url: MISTRAL_MD, source.companion_url: MISTRAL_INDEX})

    result = source.fetch(client)

    assert result.ok is True
    assert result.tokens_ok is True
    assert set(result.prices) == EXPECTED


def test_a_companion_failure_keeps_the_page_and_authorizes_nothing():
    """The pricing document is retained for post-mortem; the prices are not
    invented from slugs. The note names the companion, not a parse failure."""
    source = MistralSource()
    client = _Client({source.url: MISTRAL_MD}, boom={source.companion_url})

    result = source.fetch(client)

    assert result.ok is False
    assert result.tokens_ok is False
    assert result.prices == {}
    assert result.body == MISTRAL_MD
    assert 'companion document' in result.note
    assert source.companion_url in result.note
    assert 'parsed 0 rows' not in result.note


def test_the_join_lands_on_the_existing_book_keys():
    """Containment, not equality: the parser's supported subset must resolve to
    real rows, and the two historical rows must survive untouched."""
    book = load_book()

    for model_id in EXPECTED:
        assert f'mistral/{model_id}' in book.models

    assert 'mistral/codestral-2508' in book.models
    assert 'mistral/voxtral-small-2507' in book.models


def test_mistral_source_is_registered_before_aggregators():
    names = [source.name for source in SOURCES]
    assert names.index('mistral') < names.index('llm-prices.com')
    assert names.index('mistral') < names.index('openrouter')
