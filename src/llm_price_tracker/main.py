"""CLI.

Exit codes are the product here, not decoration. The bug that motivated this
tool was not a missing scraper — it was a scraper that had been exiting non-zero
for days with nobody consuming the signal, while a 5x price cut went unnoticed.
So: 0 clean, 1 a *watched* model's price moved, 2 a source broke. Wire it to a
timer that surfaces anything non-zero (see README).

Only watched models set exit 1. Everything else still gets fetched, diffed and
printed — it just does not fire the notification. `watch.toml` holds the split
and the reasoning; `--all` ignores it for a full audit.
"""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from .book import DATA_PATH, get_entry, load_book, model_key, save_book
from .compare import (
    Agreement,
    Drift,
    _same,
    apply_deltas,
    apply_tier_prices,
    apply_usage_prices,
    diff_book,
    is_corroborated,
    reconcile,
    usage_price_updates,
)
from .models import STANDARD, ModelEntry, Price, PriceBook
from .watch import WatchPolicy, WatchPolicyError, load_policy

app = typer.Typer(
    add_completion=False,
    help='Track published LLM prices across vendor pages and cross-check them.',
)
console = Console()

EXIT_OK = 0
EXIT_DRIFT = 1
EXIT_SOURCE_BROKEN = 2


def _money(v: float | None) -> str:
    if v is None:
        return '—'
    s = f'{v:.6f}'.rstrip('0').rstrip('.')
    return '$' + (s if '.' in s else s + '.00')


def _price_cell(p: Price | None) -> str:
    """'in/out', with a ·peak marker when a time-of-day variant exists.

    The scalar columns show the off-peak rate; without the marker a viewer
    would read it as THE price and never learn the 2x peak window exists.

    No rich markup in here on purpose: `refresh` pads this with `:>18`, and
    markup characters would count toward the width and skew the column.
    """
    if p is None:
        return '—'
    s = f'{_money(p.input)}/{_money(p.output)}'
    if p.peak is not None:
        s += '·peak'
    if p.long_context is not None:
        s += '·band'
    return s


def _cache_note(old: Price | None, new: Price | None) -> str:
    """' ·cache $0.125→—' for a cache rate that moved while in/out did not.

    Without it that row renders 'same -> same' — a false positive, which is the
    fastest way to teach a reader to skim a table of real ones.
    """
    if old is not None and new is not None and (old.input, old.output) != (
        new.input,
        new.output,
    ):
        return ''  # the rate columns already show a change
    notes = []
    for field, label in (('cache_read', 'cache'), ('cache_write', 'cache-write')):
        before = getattr(old, field, None) if old else None
        after = getattr(new, field, None) if new else None
        if before != after:
            notes.append(f'{label} {_money(before)}→{_money(after)}')
    return f' ·{", ".join(notes)}' if notes else ''


def _announce_cell(p: Price | None) -> str:
    """' → $4.00/$20.00 @2026-12-01' for a vendor-published future rate.

    Without it an announcement-only row renders as 'same -> same', which reads
    as a false positive — and a table that shows rows with nothing in them is
    one you learn to skim past.
    """
    if p is None:
        return ''
    return ''.join(
        f' → {_money(f.input)}/{_money(f.output)} @{f.effective_from}'
        for f in (p.scheduled or [])
    )


def _band_note(old: Price | None, new: Price | None) -> str:
    """' ·band >100,000 $0.50/$2.50' when the prompt-size surcharge moved.

    Rendered separately from `_cache_note` because a band change is its own
    fact: it must stay visible even when input/output moved in the same
    refresh, and a band arriving on a row whose headline rate did not change
    would otherwise print as an identical-price `CHANGED` — the kind of row a
    reader learns to skim past.
    """

    def sig(p: Price | None):
        if p is None or p.long_context is None:
            return None
        band = p.long_context
        return (
            p.long_context_above,
            band.input,
            band.output,
            band.cache_read,
            band.cache_write,
        )

    before, after = sig(old), sig(new)
    if before == after:
        return ''
    if after is None:
        return f' ·band removed (was >{before[0]:,})'
    if before is None:
        return f' ·band >{after[0]:,} {_money(after[1])}/{_money(after[2])}'
    # Name every field that moved. A band whose only change is a cache rate
    # would otherwise print the unchanged input/output and read as noise —
    # and a cache rate inside the band is exactly what a large prompt pays.
    fields = ('in', 'out', 'cache', 'cache-write')
    moved = [
        f'{label} {_money(b)}→{_money(a)}'
        for label, b, a in zip(fields, before[1:], after[1:])
        if b != a
    ]
    if before[0] != after[0]:
        moved.insert(0, f'>{before[0]:,}→{after[0]:,}')
    return ' ·band ' + ', '.join(moved)


def _fetch_or_exit(timeout: float):
    try:
        from .sources import fetch_all, save_snapshots
    except ImportError as e:  # pragma: no cover - depends on install extras
        console.print(
            f'[red]Fetching needs the optional extra:[/] uv sync --extra fetch  ({e})'
        )
        raise typer.Exit(EXIT_SOURCE_BROKEN) from e
    results = fetch_all(timeout=timeout)
    try:
        save_snapshots(results)
    except OSError as e:  # snapshots are a debugging aid, never worth failing a run
        console.print(f'[dim]raw snapshot skipped: {e}[/]')
    return results


def _report_sources(results) -> bool:
    table = Table(title='Sources', title_justify='left', pad_edge=False)
    table.add_column('source', style='cyan')
    table.add_column('status')
    table.add_column('models', justify='right')
    table.add_column('usage prices', justify='right')
    table.add_column('note', style='dim', overflow='fold')
    for r in results:
        table.add_row(
            r.source,
            '[green]ok[/]' if r.ok else '[red]BROKEN[/]',
            str(len(r.prices)),
            str(len(r.usage_prices)),
            r.note or '',
        )
    console.print(table)
    return all(r.ok for r in results)


def _shared_ids(verdicts) -> set[str]:
    """Wire ids that more than one first-party host priced in this run.

    Two hosts reselling one open-weight model each get their own verdict and
    book row; only those ids need the `<vendor>/` qualifier in a table, so
    every other row keeps its short name.
    """
    counts: dict[str, int] = {}
    for v in verdicts.values():
        if v.vendor is not None:
            counts[v.model_id] = counts.get(v.model_id, 0) + 1
    return {mid for mid, n in counts.items() if n > 1}


def _display_id(model_id: str, verdict, shared: set[str]) -> str:
    """`<vendor>/<id>` when the id is shared by two hosts, else the bare id."""
    vendor = verdict.vendor if verdict is not None else None
    if vendor is not None and model_id in shared:
        return model_key(vendor, model_id)
    return model_id


def _drift_table(
    deltas, title: str, title_style: str, shared: set[str] = frozenset()
) -> Table:
    table = Table(
        title=title,
        title_style=title_style,
        title_justify='left',
        pad_edge=False,
    )
    table.add_column('model', style='cyan')
    table.add_column('drift')
    table.add_column('book', justify='right', style='yellow')
    table.add_column('live', justify='right', style='green')
    table.add_column('corroborated by', style='dim')
    for d in deltas:
        table.add_row(
            _display_id(d.model_id, d.verdict, shared),
            d.drift.value,
            _price_cell(d.old),
            _price_cell(d.new)
            + _announce_cell(d.new)
            + _cache_note(d.old, d.new)
            + _band_note(d.old, d.new),
            ', '.join(d.verdict.corroborated_by) if d.verdict else '',
        )
    return table


@app.command()
def check(
    all_: Annotated[
        bool,
        typer.Option(
            '--all',
            help='Ignore the watch policy: every model alerts. The full audit.',
        ),
    ] = False,
    uncorroborated: Annotated[
        bool,
        typer.Option(help='Also count aggregator-only models as book drift.'),
    ] = False,
    timeout: Annotated[float, typer.Option(help='Per-request timeout (s).')] = 30.0,
    watch_config: Annotated[
        Path | None, typer.Option(help='Override the watch policy path.')
    ] = None,
    book_path: Annotated[
        Path | None, typer.Option(help='Override the book path.')
    ] = None,
) -> None:
    """Fetch every source, cross-check them, and diff against the book.

    Writes nothing. This is the command a timer runs.

    Exit 1 means a *watched* model moved (see `watch.toml`). A change to
    anything else is printed and exits 0 — reported, but not worth an alarm.
    """
    # Before the network, not after: a policy typo must not cost eight HTTPS
    # requests to discover, and it must never degrade into silence.
    try:
        policy = WatchPolicy.everything() if all_ else load_policy(watch_config)
    except WatchPolicyError as e:
        console.print(f'[red]Watch policy unusable:[/] {e}')
        raise typer.Exit(EXIT_SOURCE_BROKEN) from e

    results = _fetch_or_exit(timeout)
    sources_ok = _report_sources(results)

    verdicts = reconcile(results)
    shared = _shared_ids(verdicts)
    all_conflicts = [v for v in verdicts.values() if v.agreement is Agreement.CONFLICT]
    # Only disagreements a primary document participates in get the full
    # table. Aggregator-vs-aggregator conflicts are permanent by nature —
    # OpenRouter's routing prices legitimately diverge from list prices — and
    # a table that shows the same benign rows every day teaches you to ignore
    # the day a real one appears.
    conflicts = [v for v in all_conflicts if v.vendor_value is not None]
    agg_only = [v for v in all_conflicts if v.vendor_value is None]

    if conflicts:
        table = Table(
            title='Sources disagree — check the vendor page before trusting either',
            title_style='bold yellow',
            title_justify='left',
            pad_edge=False,
        )
        table.add_column('model', style='cyan')
        for name in sorted({n for v in conflicts for n in v.values}):
            table.add_column(name, justify='right')
        names = sorted({n for v in conflicts for n in v.values})
        for v in sorted(conflicts, key=lambda x: (x.model_id, x.vendor or '')):
            row = [_display_id(v.model_id, v, shared)]
            for n in names:
                p = v.values.get(n)
                # in/out/cache, all three. Showing only in/out made a cache-only
                # conflict render as two identical cells flagged as a conflict,
                # which reads as a false positive and teaches you to ignore the
                # table. DeepSeek's cache rate is the live example: the vendor
                # says $0.0028 and the aggregator says $0.028, 10x apart, while
                # input and output agree exactly.
                row.append(
                    (
                        f'{_money(p.input)}/{_money(p.output)}/{_money(p.cache_read)}'
                        + ('·peak' if p.peak is not None else '')
                    )
                    if p
                    else '—'
                )
            table.add_row(*row)
        table.caption = 'input / output / cache-read, USD per 1M tokens'
        table.caption_justify = 'left'
        table.caption_style = 'dim'
        console.print(table)

    if agg_only:
        names = ', '.join(sorted(v.model_id for v in agg_only))
        console.print(
            f'[dim]{len(agg_only)} aggregator-only disagreement(s), no vendor '
            f'page involved (routing vs list prices): {names}[/]'
        )

    book = load_book(book_path)
    deltas = diff_book(book, verdicts)
    usage_updates = usage_price_updates(book, results)
    if usage_updates:
        console.print(
            '[yellow]Usage prices changed:[/] ' + ', '.join(sorted(usage_updates))
        )
    changed = [d for d in deltas if d.drift in (Drift.NEW, Drift.CHANGED)]

    # Must apply the SAME corroboration filter `refresh` uses. Without it this
    # command reports ~85 permanent "out of date" rows that refresh then
    # refuses to write — a red light that can never go green. A signal nobody
    # can act on is the exact failure this tool was built to stop.
    uncorroborated_count = sum(1 for d in changed if not is_corroborated(d))
    if not uncorroborated:
        changed = [d for d in changed if is_corroborated(d)]

    watched = [d for d in changed if policy.is_watched(d.model_id)]
    background = [d for d in changed if not policy.is_watched(d.model_id)]

    # Announced: a vendor published a rate that starts on a later date. Written
    # by `refresh`, reported here, and deliberately NOT an alert — the rate in
    # force has not moved, and a daily red row for a change you were told about
    # weeks in advance is the noise this tool's two tiers exist to avoid.
    announced = [d for d in deltas if d.drift is Drift.ANNOUNCED]
    # A published future rate whose start date has already passed is still
    # sitting in `tiers.scheduled` — the page kept its 'through <date>' clause
    # after it expired, so the parse is unchanged and no delta fires. `price_at`
    # is already correct for it; only an `at=None` caller is still being quoted
    # the old rate, and only `refresh --write` can move it.
    today = datetime.now(UTC).date().isoformat()
    arrived: list[str] = []
    for model_id, entry in book.models.items():
        price = entry.standard
        if price is None:
            continue
        if any(
            f.effective_from and f.effective_from <= today
            for f in price.scheduled or []
        ):
            arrived.append(model_id)
    arrived.sort()

    # Announced table first, then background, then watched. The systemd unit's
    # ExecStopPost tails this output into the notification body, so the rows
    # that earned the alert have to be the ones nearest the bottom.
    if announced:
        console.print(
            _drift_table(
                announced,
                'Announced — published, not yet in force (recorded, no alert)',
                'green',
                shared,
            )
        )
    if arrived:
        console.print(
            f'[yellow]{len(arrived)} announced rate(s) are now in force but still '
            f'recorded as upcoming — run `refresh --write`: {", ".join(arrived)}[/]'
        )
    if background:
        console.print(
            _drift_table(
                background,
                'Background models changed — reported, not alerted',
                'dim',
                shared,
            )
        )
    if watched:
        console.print(
            _drift_table(
                watched, 'Watched models are out of date', 'bold red', shared
            )
        )

    agree = sum(1 for v in verdicts.values() if v.agreement is Agreement.AGREE)
    single = sum(1 for v in verdicts.values() if v.agreement is Agreement.SINGLE)
    absent = sum(1 for d in deltas if d.drift is Drift.ABSENT)
    console.print(
        f'\n[bold]{len({v.model_id for v in verdicts.values()})}[/] models seen · '
        f'[green]{agree}[/] corroborated by 2+ sources · '
        f'{single} single-source · [yellow]{len(all_conflicts)}[/] conflicting\n'
        f'[bold]{len(watched)}[/] watched row(s) out of date · '
        f'{len(background)} background row(s) changed (no alert) · '
        f'{absent} book row(s) no source mentioned · '
        f'{uncorroborated_count} aggregator-only model(s) not tracked'
    )

    # A broken source outranks the watch policy on purpose. A parser returning
    # nothing is exactly when filtering by model NAME is least trustworthy —
    # the watched model may be missing from the results because the page
    # changed, and a filter that reads the surviving names would conclude all
    # is well.
    if not sources_ok:
        raise typer.Exit(EXIT_SOURCE_BROKEN)
    if watched or usage_updates:
        raise typer.Exit(EXIT_DRIFT)


@app.command()
def refresh(
    write: Annotated[bool, typer.Option(help='Actually write the book.')] = False,
    uncorroborated: Annotated[
        bool,
        typer.Option(
            help='Also record models only the aggregator feed knows (unverified).'
        ),
    ] = False,
    timeout: Annotated[float, typer.Option(help='Per-request timeout (s).')] = 30.0,
    book_path: Annotated[
        Path | None, typer.Option(help='Override the book path.')
    ] = None,
) -> None:
    """Fold live prices into the book. Requires --write to touch anything."""
    results = _fetch_or_exit(timeout)
    _report_sources(results)

    verdicts = reconcile(results)
    shared = _shared_ids(verdicts)
    book = load_book(book_path)
    deltas = diff_book(book, verdicts)
    usage_updates = usage_price_updates(book, results)
    changed = [
        d for d in deltas if d.drift in (Drift.NEW, Drift.CHANGED, Drift.ANNOUNCED)
    ]

    if not uncorroborated:
        kept = [d for d in changed if is_corroborated(d)]
        skipped = len(changed) - len(kept)
        if skipped:
            console.print(
                f'[dim]Skipping {skipped} model(s) no first-party page corroborates '
                f'(--uncorroborated to include them).[/]'
            )
        changed, deltas = kept, [d for d in deltas if is_corroborated(d)]

    for d in changed:
        old = _price_cell(d.old)
        new = (
            _price_cell(d.new) + _announce_cell(d.new) + _cache_note(d.old, d.new)
            + _band_note(d.old, d.new)
        )
        console.print(
            f'  {d.drift.value:8} {_display_id(d.model_id, d.verdict, shared):34} '
            f'{old:>18} -> {new}'
        )

    for key, card in sorted(usage_updates.items()):
        rates = ', '.join(
            f'{name} {_money(rate.amount)}/{rate.per} {rate.unit}'
            for name, rate in card.rates.items()
        )
        console.print(f'  usage    {key}: {rates}')

    # Premium-tier rows are reconciled on their own channel, so they must be
    # counted here too: otherwise a Fast-only change reads as "already matches"
    # and the early return below silently drops it.
    today = datetime.now(UTC).date().isoformat()
    tier_book = apply_tier_prices(book, results, today)
    tier_changes = [
        (model_id, tier)
        for model_id, entry in tier_book.models.items()
        for tier, row in entry.tiers.items()
        if tier not in dict(book.models[model_id].tiers)
        or not _same(dict(book.models[model_id].tiers)[tier], row)
    ]
    for model_id, tier in tier_changes:
        row = tier_book.models[model_id].tiers[tier]
        console.print(f'  tier     {tier:8} {model_id:34} -> {_price_cell(row)}')

    count = len(changed) + len(usage_updates) + len(tier_changes)
    if not count:
        console.print('[green]Book already matches every source.[/]')
        return

    if not write:
        console.print(
            f'\n[yellow]{count} change(s) proposed. Nothing written.[/] '
            'Re-run with --write once the diff looks right.'
        )
        raise typer.Exit(EXIT_DRIFT)

    updated = apply_deltas(tier_book, deltas, updated_at=today)
    updated = apply_usage_prices(updated, usage_updates, updated.updated_at)
    save_book(updated, book_path)
    console.print(
        f'\n[green]Wrote {count} change(s)[/] to {book_path or DATA_PATH}'
    )


@app.command()
def show(
    filter_: Annotated[str, typer.Argument(metavar='[FILTER]')] = '',
    book_path: Annotated[
        Path | None, typer.Option(help='Override the book path.')
    ] = None,
    at: Annotated[
        str,
        typer.Option(
            help='Show the rates in force on this date (YYYY-MM-DD) instead of today.'
        ),
    ] = '',
) -> None:
    """Print the committed book. Offline — no network, no sources.

    `--at YYYY-MM-DD` reads the recorded rate history rather than the current
    rates: what a call on that date actually cost. A model whose rate has never
    moved (or moved before this book started recording) shows the same numbers
    either way; the `from` column says which observation you are looking at.
    """
    when: datetime | None = None
    if at:
        try:
            when = datetime.fromisoformat(at).replace(tzinfo=UTC)
        except ValueError:
            console.print(f'[red]--at must be YYYY-MM-DD, got {at!r}[/red]')
            raise typer.Exit(2) from None
    book = load_book(book_path)
    rows = {
        k: v
        for k, v in sorted(book.models.items())
        if not filter_ or filter_.lower() in k.lower()
    }
    table = Table(
        title=(
            f'Price book (rates in force {at})'
            if when
            else f'Price book (updated {book.updated_at})'
        ),
        title_justify='left',
        pad_edge=False,
        caption=str(book_path or DATA_PATH),
        caption_justify='left',
        caption_style='dim',
    )
    table.add_column('model', style='cyan')
    table.add_column('vendor', style='dim')
    table.add_column('input', justify='right')
    table.add_column('output', justify='right')
    table.add_column('cache read', justify='right', style='dim')
    table.add_column('from', style='dim')
    table.add_column('sources', style='dim')
    for k, entry in rows.items():
        p = entry.price_at(when) if when else entry.tiers.get(STANDARD)
        table.add_row(
            # A starred id marks a row you cannot read at face value -- a
            # retired id that still bills, a reroute with a date on it. The
            # note itself goes under the table, not in a column: it is a
            # sentence, and a prose column collapses the eight numeric ones
            # to nothing on any terminal narrower than very wide.
            f'{k} *' if entry.note else k,
            entry.vendor,
            _money(p.input) if p else '—',
            _money(p.output) if p else '—',
            _money(p.cache_read) if p else '—',
            (p.effective_from or 'pre-history') if p else '—',
            ', '.join(entry.sources),
        )
    console.print(table)
    for k, entry in rows.items():
        if entry.note:
            console.print(f'[yellow]* {k}[/] — {entry.note}')
    # The prompt-size surcharge is a second rate the model charges, and a book
    # that prints only the cheaper band silently under-quotes every large
    # prompt. Shown for `--at` too: the band of the row in force on that date
    # is what a 120k-token call was billed at.
    for k, entry in rows.items():
        p = entry.price_at(when) if when else entry.tiers.get(STANDARD)
        if p is not None and p.long_context is not None:
            console.print(
                f'[dim]{k} ·band >{p.long_context_above:,} '
                f'{_money(p.long_context.input)}/{_money(p.long_context.output)}[/]'
            )
    if not when:
        # The rate in force is not the whole vendor fact. A published future
        # rate that `show` silently omits is the same quiet wrongness this whole
        # repository exists to end — the doubling lands with no warning.
        for k, entry in rows.items():
            price = entry.tiers.get(STANDARD)
            if price is not None and price.scheduled:
                console.print(f'[dim]{k} {_announce_cell(price).strip()}[/]')
    console.print(f'{len(rows)} of {len(book.models)} model(s)')


def _percentage(value: float, reference: float | None) -> float | None:
    if reference is None or reference == 0:
        return None
    return value / reference * 100


def _percent(value: float | None) -> str:
    if value is None:
        return '—'
    return f'{value:,.3f}'.rstrip('0').rstrip('.') + '%'


def _relative_cell(value: float | None, reference: float | None) -> str:
    if value is None:
        return '—'
    return f'{_money(value)} · {_percent(_percentage(value, reference))}'


def _pick_model(
    book: PriceBook, prompt: str, *, exclude: str | None = None
) -> str | None:
    rows = []
    for model_id, entry in sorted(book.models.items()):
        price = entry.standard
        if price is None or model_id == exclude:
            continue
        # The first field is a hidden stable identity. Repeating the model id in
        # the display fields keeps it searchable while parsing remains exact.
        rows.append(
            '\t'.join(
                (
                    model_id,
                    model_id,
                    entry.vendor,
                    _money(price.input),
                    _money(price.output),
                    _money(price.cache_read),
                    _money(price.cache_write),
                )
            )
        )

    try:
        result = subprocess.run(
            [
                'fzf',
                '--reverse',
                '--cycle',
                '--no-multi',
                '--delimiter=\\t',
                '--with-nth=2..',
                '--prompt',
                f'{prompt}: ',
                '--header',
                'model\tvendor\tinput\toutput\tcache read\tcache write',
            ],
            input='\n'.join(rows) + '\n',
            text=True,
            stdout=subprocess.PIPE,
            check=False,
        )
    except FileNotFoundError as e:
        console.print('[red]fzf is required for interactive model selection.[/]')
        raise typer.Exit(2) from e

    if result.returncode in (1, 130):
        return None
    if result.returncode != 0:
        console.print(f'[red]fzf failed with exit status {result.returncode}.[/]')
        raise typer.Exit(2)

    # Inherited fzf options may add metadata lines (`--expect`,
    # `--print-query`). The accepted row is always the final output line.
    output_lines = result.stdout.rstrip('\n').splitlines()
    return output_lines[-1].split('\t', 1)[0] if output_lines else None


def _resolve_model_id(model_id: str, book: PriceBook) -> str:
    entry = get_entry(model_id, book)
    if entry is None:
        console.print(f'[red]Unknown or ambiguous model:[/] {model_id}')
        raise typer.Exit(EXIT_DRIFT)
    if entry.standard is None:
        console.print(f'[red]Model has no standard price tier:[/] {entry.id}')
        raise typer.Exit(EXIT_DRIFT)
    # The row's own key, not its id: keys are `<vendor>/<id>` now, and
    # callers index `book.models` with whatever this returns.
    for key, candidate in book.models.items():
        if candidate is entry:
            return key
    return model_key(entry.vendor, entry.id)


@app.command()
def relative(
    reference: Annotated[
        str,
        typer.Argument(help="Reference model id, or 'fzf' to select interactively."),
    ],
    comparison: Annotated[
        str | None,
        typer.Argument(
            help="Optional model to compare, or 'fzf' to select interactively."
        ),
    ] = None,
    book_path: Annotated[
        Path | None, typer.Option(help='Override the book path.')
    ] = None,
) -> None:
    """Compare standard token rates as percentages of a reference model."""
    book = load_book(book_path)
    interactive_reference = reference.casefold() == 'fzf'

    if interactive_reference:
        reference_id = _pick_model(book, 'Reference model')
        if reference_id is None:
            raise typer.Exit(130)
    else:
        reference_id = _resolve_model_id(reference, book)

    interactive_comparison = (comparison is None and interactive_reference) or (
        comparison is not None and comparison.casefold() == 'fzf'
    )
    if interactive_comparison:
        comparison_id = _pick_model(
            book,
            'Comparison model',
            exclude=reference_id,
        )
        if comparison_id is None:
            raise typer.Exit(130)
    elif comparison is not None:
        comparison_id = _resolve_model_id(comparison, book)
    else:
        comparison_id = None

    reference_entry = book.models[reference_id]
    reference_price = reference_entry.standard
    assert reference_price is not None  # guaranteed by picker/resolution filters

    if comparison_id is not None:
        peer = book.models[comparison_id].standard
        if peer is not None and (peer.input, peer.output) == (
            reference_price.input,
            reference_price.output,
        ):
            # Identical headlines are common and they make this command look
            # like it found nothing: every percentage reads 100% while the real
            # difference sits in the cache rates and the prompt-size band.
            console.print(
                '[dim]Both list at '
                f'{_money(reference_price.input)}/{_money(reference_price.output)} — '
                'the percentages below are identical by construction; the '
                'difference is in the cache rates and any ·band.[/]'
            )

    if comparison_id is not None:
        model_ids = [reference_id]
        if comparison_id != reference_id:
            model_ids.append(comparison_id)
    else:
        model_ids = [
            model_id
            for model_id, entry in book.models.items()
            if entry.standard is not None
        ]
        model_ids.sort(
            key=lambda model_id: (
                book.models[model_id].standard.input / reference_price.input
                if reference_price.input
                else float('inf'),
                model_id,
            )
        )

    table = Table(
        title=f'Standard prices relative to {reference_id}',
        title_justify='left',
        pad_edge=False,
        caption='USD per 1M tokens · each percentage is relative to the same column',
        caption_justify='left',
        caption_style='dim',
    )
    table.add_column('model', style='cyan')
    table.add_column('vendor', style='dim')
    table.add_column('input', justify='right')
    table.add_column('output', justify='right')
    table.add_column('cache read', justify='right')
    table.add_column('cache write', justify='right')

    for model_id in model_ids:
        entry = book.models[model_id]
        price = entry.standard
        assert price is not None  # model_ids contains standard-tier entries only
        style = 'bold green' if model_id == reference_id else None
        table.add_row(
            model_id,
            entry.vendor,
            _relative_cell(price.input, reference_price.input),
            _relative_cell(price.output, reference_price.output),
            _relative_cell(price.cache_read, reference_price.cache_read),
            _relative_cell(price.cache_write, reference_price.cache_write),
            style=style,
        )

    console.print(table)
    console.print(f'{len(model_ids)} model(s) · reference = 100%')


@app.command()
def identical(
    book_path: Annotated[
        Path | None, typer.Option(help='Override the book path.')
    ] = None,
) -> None:
    """Models that list at exactly the same input/output rate, across vendors.

    Read-only and offline. Identical headline prices are common — 14 groups in
    this book — and they are the least informative rows a comparison can show:
    inside such a group the ladder is decided entirely by the cache rates and
    the prompt-size band, which is where the bill actually differs. That is
    also why `relative` between two members reads 100% across the board.

    Cross-vendor only. Several ids from ONE vendor at the same price is a
    product line, not a convergence.
    """
    book = load_book(book_path)
    groups: dict[tuple[float, float], list[ModelEntry]] = {}
    for entry in book.models.values():
        price = entry.standard
        if price is None:
            continue
        groups.setdefault((price.input, price.output), []).append(entry)

    rows = sorted(
        (key, entries)
        for key, entries in groups.items()
        if len({e.vendor for e in entries}) > 1
    )
    if not rows:
        console.print('No cross-vendor models share a list price.')
        return

    table = Table(title='Identical list prices', title_justify='left', pad_edge=False)
    table.add_column('input/output', justify='right')
    table.add_column('n', justify='right')
    table.add_column('models', overflow='fold')
    table.add_column('vendors', style='dim', overflow='fold')
    for (inp, outp), entries in rows:
        entries.sort(key=lambda e: e.id)
        table.add_row(
            f'{_money(inp)}/{_money(outp)}',
            str(len(entries)),
            ', '.join(e.id for e in entries),
            ', '.join(sorted({e.vendor for e in entries})),
        )
    console.print(table)
    console.print(
        f'{len(rows)} group(s) covering {sum(len(e) for _, e in rows)} model(s) — '
        'inside a group the difference is in the cache rates and the band, '
        'not the headline.'
    )


@app.command()
def init(
    book_path: Annotated[
        Path | None, typer.Option(help='Override the book path.')
    ] = None,
) -> None:
    """Create an empty book. Only needed once, to bootstrap a fresh checkout."""
    target = book_path or DATA_PATH
    if target.exists():
        console.print(f'[yellow]{target} already exists — refusing to clobber it.[/]')
        raise typer.Exit(EXIT_DRIFT)
    save_book(PriceBook(updated_at=datetime.now(UTC).date().isoformat()), target)
    console.print(
        f'[green]Created[/] {target}. Now run: llm-price-tracker refresh --write'
    )


if __name__ == '__main__':
    app()
