# Tests

```sh
uv run pytest                                  # all tests, about 20 seconds
uv run pytest --cov=assistant_tools            # with branch coverage (CI requires 95%)
```

Every test gets a fresh service on the real dataset and its own actions log in a temporary
folder, so no test depends on another. Test names are sentences, and tests name the records
they are about (S006, L057, P004...), so each one can be checked against the data by hand.

## Where each requirement is tested

| Requirement (from the assignment) | Tests |
|---|---|
| Request and response format, the shape of `data` in `sample_calls.json` | `test_contract.py`: every sample call returns exactly the documented response, alone and in sequence |
| `GET /tools`: name, description and JSON schema a model can act on | `test_contract.py`: eight tools, strict schemas, every error code explained, "now" stated, the reschedule rules listed, the schema enforced |
| Error codes chosen to fit | `test_access.py` (forbidden, not_found, needs_clarification), `test_validation.py` and `test_actions.py` (invalid_request) |
| Privacy: a caller gets only what they may see | `test_privacy.py` compares every read tool, for every caller and every student, with an oracle built from the raw JSON, and scans each answer for phone numbers, emails and internal notes. `test_access.py` covers identity checks and one-sided links |
| The model can be tricked into asking for anything | `test_access.py`: identity smuggled into `args`, mismatched `caller_id` and `role`; `test_privacy.py`: the prompt injection in S010 never reaches the model |
| No wrong answers presented as right | `test_read_tools.py`: warnings on S006, S068 and L057, `not_found` for a missing roadmap; `test_faq_search.py`: unanswerable questions return nothing and outdated policies are never returned; `test_dataset.py`: data that cannot be fixed safely stops startup |
| Actions are real: a wrong action is refused | `test_actions.py` and `test_policy.py`: every reschedule rule at its boundary; refusals change nothing and log nothing |
| Actions are logged and visible to later calls | `test_actions.py`: a reschedule shows in `list_sessions` and frees its old slot; `test_state.py`: a restart replays the log |
| `POST /reset` restores the data and clears the log | `test_state.py`, plus a reschedule, list and reset sequence over HTTP in `test_http.py` |
| "Now" comes from `meta.json` | `test_dataset.py`, and every time-based test uses 2026-12-21 10:00 IST |
| Messy data | `test_dataset.py`: each cleaning step, and the exact list of issues logged at startup |
| One command to start | `test_main.py` starts `python -m assistant_tools` as a subprocess and calls it |
| HTTP behaviour | `test_http.py`: status codes, malformed or oversized bodies, unknown paths and methods, a server-side bug becoming a 500 |
