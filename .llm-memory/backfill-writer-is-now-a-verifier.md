# The backfill writer is now a verifier, not a reconstruction
tags = #architecture-decision-record #tooling #price-history #prices

`scripts/backfill_price_history.py` rebuilt `history` from the commits that
touched `prices.json`. That is a write path that cannot tell a vendor change
from a curated correction: it re-derives whatever timeline git records, so a
hand repair is undone and the current tier is re-dated to the last commit.
When the DeepSeek 2026-09-26 observation was deleted as a parser artefact
([[peak-windows-carry-a-weekday-restriction]]), the next run would have put it
back and re-stamped the restored peak row.

The script is retired to a verifier. `--write` now serialises the
reconstruction only when every model's `history` and current `effective_from`
already match the commits; any difference prints a conflict list, exits 2 and
writes nothing. There is no `--force`, and the refusal is computed before the
single write, so a conflict on one row aborts the whole run rather than
serialising the rows that happened to agree.

The accepted cost, written into the docstring: a legacy row missing its
timestamp, or any curated correction, now makes the script refuse instead of
completing it. Reconstruction output remains available as a dry run — that is
what it is for now. A correction-aware rebuild (a sidecar of ignored
observations) was rejected as more machinery than a one-shot migration needs.

The guard already earns its keep beyond DeepSeek: the committed book diverges
from git for `gemini-2.5-flash-image` too, and a dry run now names both
instead of quietly rewriting them.

See [[rate-history-effective-from]] for the schema this protects.

# sources

conversation 2026-12-02 — DeepSeek peak repair and the writer that would undo it — uid: 1f3e4e764b77
