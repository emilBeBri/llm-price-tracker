"""The Source port, plus the guardrail every source inherits.

A source is one place that claims to know a price. There is deliberately more
than one, because the failure mode this tracker exists to catch is not "no data"
— it is **a single source being confidently wrong**. Observed within one week:

  * llm-prices.com had `o3` at its pre-cut launch price of 10/40 (real: 2/8) and
    DeepSeek's cache rate off by 10x.
  * A local docs mirror crawled three days stale missed a 5x cut to GPT-5.6 Luna
    and reported the old price with no indication anything had changed.

Either source alone reads as authoritative. Only the disagreement between them
is informative, which is why `fetch_all` collects everything rather than picking
a winner, and `compare` reports conflicts instead of resolving them.
"""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from ..models import Price, UsagePrice


@dataclass(frozen=True)
class SourceResult:
    """What one source returned on one run."""

    source: str
    url: str
    ok: bool
    prices: dict[str, Price] = field(default_factory=dict)
    # Why it failed, or what looked off about a success.
    note: str | None = None
    # The raw fetched document, kept so a bad parse can be post-mortemed after
    # the live page has moved on. None only when the HTTP request itself failed.
    body: str | None = field(default=None, repr=False)
    usage_prices: dict[str, UsagePrice] = field(default_factory=dict)
    # PREMIUM service-tier rates: {tier: {model_id: Price}}. Additive on
    # purpose — `prices` stays the standard channel, and every vendor or
    # aggregator parser keeps working untouched. Reconciled by (model, tier),
    # so a Fast-only change never appears as a Standard change.
    tier_prices: dict[str, dict[str, Price]] = field(default_factory=dict)
    # Whether the TOKEN channel passed its own guards: `prices` is non-empty and,
    # when `expect` is configured, at least one sentinel matched. Deliberately
    # independent of `ok`, which ALSO covers the usage-price expectations — a
    # source whose image fee vanished still publishes a perfectly good token
    # table, and dropping it left 17 vendor rows (and a real price rise) out of
    # the diff for a week.
    #
    # Required and keyword-only: a forgotten flag must fail at construction, not
    # quietly produce another checker that sees nothing.
    #
    # `prices` may be non-empty while this is False. That payload is post-mortem
    # evidence and must never reach the diff.
    tokens_ok: bool = field(kw_only=True)


def dollars(text: str) -> float | None:
    """First USD amount in a string. '$0.075 (text/image)' -> 0.075.

    Takes the FIRST match on purpose: vendors render a struck-through list price
    before the effective one, and the effective price is not always second.
    Sources that need the other cell should split the text themselves.
    """
    m = re.search(r'\$\s*([0-9][0-9,]*(?:\.[0-9]+)?)', text)
    return float(m.group(1).replace(',', '')) if m else None


class Source(ABC):
    """One price source. Subclasses implement `parse`; the base handles the rest.

    `accept` is per-source and load-bearing, not boilerplate. These docs sites
    content-negotiate, and the same URL yields genuinely different documents:
    developers.openai.com returns 19KB of markdown pipe-tables or 587KB of HTML
    depending on this header alone. A single shared Accept across sources fed
    markdown to an HTML parser and produced zero models for days.

    The rule is that `accept` must match what `parse` expects — NOT that any one
    format is better. It cuts both ways: OpenAI's markdown is the richer
    document (the HTML renders half its tables client-side), while Google's and
    DeepSeek's parsers need the HTML.
    """

    name: str
    url: str
    accept: str = 'text/html,*/*'
    # Model-id fragments that must appear in a successful parse. These are
    # identifiers, not prices, so they change rarely — which makes them a clean
    # signal that the page structure drifted rather than that prices moved.
    # A second document this parser needs — an id index, a catalogue. None
    # when the page carries everything. Fetched with the same Accept header and
    # handed to `parse` as its second argument, so parsing stays pure and no
    # source stores state between runs.
    companion_url: str | None = None
    expect: tuple[str, ...] = ()
    expect_usage: tuple[str, ...] = ()

    @abstractmethod
    def parse(
        self, body: str, companion: str | None = None
    ) -> dict[str, Price]:
        """Turn a fetched page into {vendor model id: Price}. Empty == drifted.

        `companion` is the `companion_url` document, or None for every source
        that declares none. A parser that needs it must return {} rather than
        guess identities when it is missing.
        """

    def parse_usage_prices(self, body: str) -> dict[str, UsagePrice]:
        """Image modalities and service fees; absent on token-only sources."""
        return {}

    def parse_tiers(self, body: str) -> dict[str, dict[str, Price]]:
        """Premium service-tier rates {tier: {model: Price}}; none by default.

        Additive: a source that publishes only a standard table keeps working
        unchanged, and a parser that grows a premium table declares it here.
        """
        return {}

    def fetch(self, client) -> SourceResult:
        body: str | None = None
        try:
            resp = client.get(self.url, headers={'Accept': self.accept})
            resp.raise_for_status()
            body = resp.text
            companion = None
            if self.companion_url:
                try:
                    extra = client.get(
                        self.companion_url, headers={'Accept': self.accept}
                    )
                    extra.raise_for_status()
                    companion = extra.text
                except Exception as e:  # noqa: BLE001 - same rule as the body
                    # Without the companion this parser cannot name its rows,
                    # and inventing ids from the page would be a second,
                    # unreviewed identity source. Report the companion, not a
                    # parse failure: the page was never parsed.
                    return SourceResult(
                        self.name,
                        self.url,
                        False,
                        note=(
                            f'companion document {self.companion_url} failed: '
                            f'{type(e).__name__}: {e}'
                        ),
                        body=body,
                        tokens_ok=False,
                    )
            prices = self.parse(body, companion)
            usage_prices = self.parse_usage_prices(body)
            tier_prices = self.parse_tiers(body)
        except Exception as e:  # noqa: BLE001 - one bad source must not kill a run
            return SourceResult(
                self.name,
                self.url,
                False,
                note=f'{type(e).__name__}: {e}',
                body=body,
                tokens_ok=False,
            )

        # Token-channel validity is decided HERE, before either failure return.
        # The usage-fee branch is reported first, so a result that failed BOTH
        # guards carries the fee note while its token rows are garbage — reading
        # the note to decide whether tokens are trustworthy would authorize
        # exactly the rows this guard exists to refuse.
        missing = [a for a in self.expect if not any(a in mid for mid in prices)]
        tokens_ok = bool(prices) and not (
            self.expect and len(missing) == len(self.expect)
        )

        if not prices and not usage_prices:
            return SourceResult(
                self.name,
                self.url,
                False,
                note='fetched, but parsed 0 models or usage prices — page structure changed',
                body=body,
                tokens_ok=tokens_ok,
            )
        missing_usage = [
            key
            for key in self.expect_usage
            if not any(key in price_id for price_id in usage_prices)
        ]
        if missing_usage:
            return SourceResult(
                self.name,
                self.url,
                False,
                prices=prices,
                usage_prices=usage_prices,
                tier_prices=tier_prices,
                note=f'expected usage prices absent: {", ".join(missing_usage)}',
                body=body,
                tokens_ok=tokens_ok,
            )
        if self.expect and len(missing) == len(self.expect):
            return SourceResult(
                self.name,
                self.url,
                False,
                prices=prices,
                tier_prices=tier_prices,
                note=(
                    f'parsed {len(prices)} rows but none match {list(self.expect)} '
                    f'— page structure changed'
                ),
                body=body,
                tokens_ok=tokens_ok,
            )
        note = (
            f'expected id(s) absent (renamed?): {", ".join(missing)}'
            if missing
            else None
        )
        return SourceResult(
            self.name,
            self.url,
            True,
            prices=prices,
            usage_prices=usage_prices,
            tier_prices=tier_prices,
            note=note,
            body=body,
            tokens_ok=tokens_ok,
        )
