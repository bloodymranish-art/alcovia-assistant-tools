# Alcovia assistant tools

The tool layer behind the Alcovia assistant: eight tools over HTTP, plus `GET /tools` and `POST /reset` ([assignment](https://github.com/gaurav-alcovia/sde-intern-take-home/blob/main/ASSIGNMENT.md)). Python standard library only.

## Run

```sh
python -m assistant_tools        # Python 3.11+, nothing to install -> http://127.0.0.1:8000
```

`--port`, `--host`, `--data-dir` and `--actions-log` (or `PORT`, `HOST`, `DATA_DIR`, `ACTIONS_LOG`) change the defaults. Docker: `docker compose up --build`. At startup the service logs each data fix it made and replays `actions_log.jsonl`, so a restart keeps earlier actions; `POST /reset` restores the data and empties the log.

Checks: `uv run pytest`, `uv run ruff check .`, `uv run mypy` (also in CI). [tests/README.md](tests/README.md) maps each requirement to its tests.

## What I found in the data

| Finding | What the service does |
|---|---|
| Phones, emails, coach and parent names, `internal_note` (S012's is sensitive, S010's is a prompt injection) | Never loaded, so no tool can return them |
| ST011 is `" aarav khanna"`, L010 says `st003`, S057 appears twice | Cleaned; the identical duplicate kept once |
| S007 and S008 are in UTC | Converted; all times are shown in IST. S007 is today 11:30, too soon to move |
| S006 (15 Dec) is still `scheduled` | Listed as past, with a warning; cannot be moved |
| S068 falls in the winter break (F016: 30 Dec to 3 Jan) | Warning, which clears once it is moved out |
| L006, L023, L042 use DD/MM/YYYY; logs are unsorted | Read day first (17/12/2026 proves it); sorted |
| L057 (18 Dec) says ST002's prototype is pending; the roadmap (1 Dec) says done | Status kept, with a warning quoting the note |
| F002 and F003 are older versions of F017 and F018 | Only the current version is searchable |
| F020 and F021 are `internal` | Coaches only |
| ST015 has no roadmap; P004 has two children; ST008 has two parents | `not_found` after the access check; asks which child; both parents see ST008 |

## Decisions and assumptions

- **Identity.** `caller_id` must exist for its `role`, and a parent or coach link counts only when both records agree. "Now" comes from `meta.json`, never the clock.
- **Error codes.** `forbidden`: who asks. `invalid_request`: what is asked (bad arguments, or a programme rule). `not_found`: unknown ID. `needs_clarification`: only the user can answer. Another family's student is `forbidden`, and refusals never name them. Tool answers are HTTP 200; other statuses are transport errors, in the same envelope.
- **Arguments** must match the published schema, so a smuggled `caller_id` is refused. `student_id` may be left out when the caller has exactly one student.
- **No guesses.** Names match whole words or their starts, never typos. Doubtful records carry `warnings`; clean ones keep the sample shape.
- **Sessions.** `upcoming`: scheduled and starting after now. `past`: started. No status: all, including cancelled.
- **Rescheduling** follows the current FAQ (F017): 12 hours' notice for the old and the new time, and 3 reschedules per student per calendar month, counted from the action log. Also refused: sessions not scheduled, the winter break, the time it already has, and overlaps with the student's or the mentor's other sessions, without revealing the other family. Assumed: at most 90 days ahead; a time without an offset is IST; a date without a time gets asked about; the rules bind coaches too.
- **FAQ search** scores word overlap, weighted by rarity and helped by synonyms (move → reschedule), and returns up to 3 entries above a threshold; if none answers the question, the list is empty.
- **Actions** are appended to `actions_log.jsonl` and synced to disk before state changes. One lock serialises calls: simple, and enough at this scale.

**Layout:** one module per concern (`dataset`, `access`, `policy`, `tools`, `service`, `server`), so each rule lives in one place.
