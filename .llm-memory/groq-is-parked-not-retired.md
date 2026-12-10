# Groq is parked from the run: an unreachable source that never recovers drowns the alarm
tags = #architecture-decision-record #sources #environment

`console.groq.com` answers every path with
`403 {"error":{"message":"Access denied. Please check your network settings."}}`
— `/docs/models`, `/docs/models.md`, `/llms.txt` — with a browser User-Agent and
with the library one, across two days of attempts, while every other host in the
same run answered normally. The cause is unestablished; an API key is not the
answer either, since this is a public documentation page refused at the edge,
not an auth challenge.

The source is removed from `SOURCES` in `sources/__init__.py`, not deleted.
`GroqSource`, its parser fixtures and the six `groq/*` book rows all stay; the
last observation on those rows is 2026-11-01, so they are frozen facts and
already read as "no source mentioned" on every run.

The trade-off is deliberate and one-sided in practice: leaving it registered
made every nightly `check` exit 2 for a source that cannot recover on its own,
which is the exact noise that teaches you to ignore the one alert that matters —
the same argument `alert-tiers-are-not-data-tiers` makes from the other side.
Retiring the class instead would have thrown away a working parser, and the
block may lift.

To revive: put `GroqSource()` back in `SOURCES`, run `check`, and only then
consider a `refresh --write`. Nothing else depends on it. See
[[a-source-may-need-a-second-document]] for the other December source repair.

# sources

conversation 2026-12-10 — user reports no Groq API key; source parked — uid: 23aa7fbb2809
