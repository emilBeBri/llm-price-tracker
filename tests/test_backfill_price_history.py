"""The backfill writer is retired to a verifier.

It may serialise a book that already agrees with git, and must refuse a
timeline git cannot reproduce. Regression: after the DeepSeek peak repair the
book deliberately omits the 2026-09-26 observation (a parser artefact landed
as a rate). A reconstruction from commits would resurrect that row and
re-date the current one, silently undoing the correction.
"""

from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path

SCRIPT = (
    Path(__file__).resolve().parent.parent / 'scripts' / 'backfill_price_history.py'
)

PEAK = {
    'input': 0.15,
    'output': 0.6,
    'cache_read': 0.003,
    'effective_from': '2026-09-10',
    'peak': {'input': 0.3, 'output': 1.2, 'cache_read': 0.006},
    'peak_windows': [
        {'start': '01:00', 'end': '04:00', 'days': [1, 2, 3, 4, 5]},
        {'start': '06:00', 'end': '10:00', 'days': [1, 2, 3, 4, 5]},
    ],
}
NO_PEAK = {
    'input': 0.15,
    'output': 0.6,
    'cache_read': 0.003,
    'effective_from': '2026-09-26',
}


def entry(model_id: str, tier: dict) -> dict:
    return {
        'id': model_id,
        'vendor': 'deepseek',
        'tiers': {'standard': copy.deepcopy(tier)},
        'sources': ['deepseek'],
    }


def load(tmp_path, *, commits, books, book):
    spec = importlib.util.spec_from_file_location('backfill_price_history', SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    mod.BOOK = tmp_path / 'prices.json'
    mod.BOOK.write_text(
        json.dumps(book, indent=2, ensure_ascii=False) + '\n', encoding='utf-8'
    )

    def git(*args):
        if args[0] == 'log' and '--reverse' in args:
            return ''.join(f'{sha} {date}\n' for sha, date in commits)
        if args[0] == 'log':
            return f'{commits[-1][1]}\n'
        if args[0] == 'show':
            return json.dumps(books[args[1].split(':')[0]])
        raise AssertionError(args)

    mod.git = git
    return mod


def test_repaired_deepseek_shape_is_refused(tmp_path):
    """The real repair: flash has no history and keeps the 09-10 date."""
    commits = [
        ('a1', '2026-09-10'),
        ('b2', '2026-09-26'),
        ('c3', '2026-12-02'),
    ]
    books = {
        'a1': {'models': {'deepseek-flash': entry('deepseek-flash', PEAK)}},
        'b2': {'models': {'deepseek-flash': entry('deepseek-flash', NO_PEAK)}},
        'c3': {'models': {'deepseek-flash': entry('deepseek-flash', PEAK)}},
    }
    book = {'models': {'deepseek-flash': entry('deepseek-flash', PEAK)}}
    mod = load(tmp_path, commits=commits, books=books, book=book)
    before = mod.BOOK.read_bytes()
    assert mod.main(['backfill', '--write']) == 2
    assert mod.BOOK.read_bytes() == before


def test_refusal_aborts_every_row_not_just_the_conflicting_one(tmp_path):
    """A row git reproduces exactly must not be serialised either."""
    commits = [('a1', '2026-09-10'), ('b2', '2026-09-26'), ('c3', '2026-12-02')]
    other = {'input': 1.0, 'output': 2.0, 'effective_from': '2026-09-10'}
    books = {
        'a1': {
            'models': {
                'deepseek-flash': entry('deepseek-flash', PEAK),
                'other': entry('other', other),
            }
        },
        'b2': {
            'models': {
                'deepseek-flash': entry('deepseek-flash', NO_PEAK),
                'other': entry('other', other),
            }
        },
        'c3': {
            'models': {
                'deepseek-flash': entry('deepseek-flash', PEAK),
                'other': entry('other', other),
            }
        },
    }
    book = {
        'models': {
            'deepseek-flash': entry('deepseek-flash', PEAK),
            'other': entry('other', other),
        }
    }
    mod = load(tmp_path, commits=commits, books=books, book=book)
    before = mod.BOOK.read_bytes()
    assert mod.main(['backfill', '--write']) == 2
    assert mod.BOOK.read_bytes() == before


def test_a_book_that_agrees_with_git_is_serialised_unchanged(tmp_path):
    commits = [('a1', '2026-09-10')]
    books = {'a1': {'models': {'deepseek-flash': entry('deepseek-flash', PEAK)}}}
    mod = load(
        tmp_path,
        commits=commits,
        books=books,
        book=copy.deepcopy(books['a1']),
    )
    before = mod.BOOK.read_bytes()
    assert mod.main(['backfill']) == 0
    assert mod.main(['backfill', '--write']) == 0
    assert mod.BOOK.read_bytes() == before
