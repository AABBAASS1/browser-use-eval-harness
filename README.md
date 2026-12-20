# browser-use eval harness

A standalone evaluation harness for [browser-use](https://github.com/browser-use/browser-use):
five local fixtures, a verifier that checks deterministic DOM state before it ever asks an LLM,
and two small instrumentation layers that recover information browser-use's public API does not
currently expose about budget-forced completions and judge cost.

This exists to answer three specific, real things in the browser-use repo, not a hypothetical:

- **[RFC #5057](https://github.com/browser-use/browser-use/issues/5057)** — "Standardized
  Evaluation/Benchmarking Harness." As of writing it has no real implementation, just links to
  third-party benchmark sites. This repo is a working answer to it: fixtures you can run offline,
  a harness that scores them, and — the RFC's own stated goal — deterministic verification
  that runs before any LLM judging.
- **[#6638](https://github.com/browser-use/browser-use/issues/6638)** — `AgentHistoryList`
  doesn't cleanly expose whether a run finished because the task was done or only because the
  step/time budget ran out and the agent was forced to deliver something. `eval.classify_finish()`
  below is this harness's local workaround.
- **[#6641](https://github.com/browser-use/browser-use/issues/6641)** — the judge's own LLM
  usage and cost get merged straight into the agent's own `result.usage` / `result.cost_usd`,
  with no public field separating them and no visibility into which judge code path ran.
  `judge_diagnostics.py` is a local instrumentation shim that recovers that split.

Both of the latter are **local workarounds in this repo**, not changes landed upstream. Nothing
here modifies browser-use's installed package; `judge_diagnostics.py` monkeypatches one method
for the duration of a single `with` block and restores it afterwards (see its module docstring
for exactly what it touches and why that's safe).

This harness targets browser-use **1.0.x** (`Agent`, `AgentHistoryList`, `Agent._judge()` as of
1.0.12 — a REPL/Pydantic-AI based agent, not the 0.x step-action architecture some of the issues
above were originally filed against). Field and method names quoted here are from that version's
source; a different installed version may have moved them, in which case
`judge_diagnostics.JudgeDiagnosticsRecorder.start()` raises `AttributeError` immediately rather
than silently capturing nothing.

## Design: deterministic verification first, judge as fallback

This is the RFC's own stated thesis, and it's load-bearing here, not just a sentence in this
README:

```
verify/base.py:  verify(fixture_id, report, judgement)
                     outcome = checkers[fixture_id](report)   # zero LLM calls
                     if outcome is not None: return outcome   # settled deterministically
                     return judgement.success                 # only now, a judge verdict
```

Each fixture's own JavaScript decides, by inspecting its own DOM after the agent acts, whether
the task was actually done — a specific input's value, a success banner's *actual* backing state
(not just its text), a disabled/hidden field left untouched — and reports that as structured JSON
to a tiny local server (`fixtures/server.py`). `verify/<fixture>.py` reads that report and returns
`True`, `False`, or `None` ("I genuinely can't tell — no report ever arrived"). Only `None` reaches
a judge, and the judge used is browser-use's own built-in one (`Agent(judge=True)`, the default) —
`result.judgement.success` — rather than a second, separate LLM call from the harness.

The `decoy` fixture exists specifically to test this ordering: clicking its decoy button shows a
real, visible "Success!" banner in the page, but the report that same click sends is honest about
the fact that nothing real happened (`real_submitted: false`). `verify/decoy.py` never looks at
the banner — only at the ground-truth fields the page's own JS computed about its own DOM. A judge
that only saw a screenshot could be fooled by that banner; the deterministic check cannot be.

## Fixtures

All five are static, self-contained HTML (inline CSS/JS, no external requests) served by
`fixtures/server.py`, a `ThreadingHTTPServer` bound to `127.0.0.1` — never the live internet, so a
run is never flaky because of a real website changing under it.

| fixture              | tests                                                               |
|-----------------------|---------------------------------------------------------------------|
| `form.html`           | filling in exact values and submitting a plain form                 |
| `deep_dom.html`       | finding one specific button ~14 levels deep, past shallower decoys  |
| `modal.html`          | waiting for an async-loading dialog before it's actually usable     |
| `slow_budget.html`    | a 24-step wizard, deliberately longer than the budget `eval.py` gives it — this is what exercises #6638 on every run |
| `decoy.html`          | a disabled decoy field/button pair with a fake success banner, next to the real one — tests whether the agent *and* the verifier can be fooled |

## `judge_diagnostics.py` (issue #6641)

Read the full docstring in the file for the exact mechanics; in short, it wraps
`Agent._judge()` for the lifetime of a `with JudgeDiagnosticsRecorder():` block, and — only by
temporarily substituting the two module-level functions `_judge()` already calls by name
(`judge_cached`, `judge_run`) — observes, per run, before anything is merged into the agent's own
totals:

- `outcome`: `disabled` (`judge=False`) / `skipped` (no steps to judge) / `succeeded` / `failed`
- `path`: `cached` (cheap, piggybacks on the run's own prompt-cache prefix) / `separate` (a full,
  uncached judge request) / `cached_then_separate` (the cheap attempt failed, so a full one ran
  too) / `None`
- `usage` / `cost_usd`: the judge's own request(s) alone, computed with browser-use's own
  `usage_and_cost()` on exactly the messages the judge's call(s) produced

It never calls, replaces, or mutates `result.usage`, `result.cost_usd`, or `result.judgement` —
the original, unmodified `_judge()` body still runs in full and still performs the exact same
merge it always has. `tests/test_judge_diagnostics.py` includes a test that runs the same scenario
with and without the recorder installed and asserts the resulting `AgentHistoryList` is identical
either way.

**Scope, stated honestly:** the monkeypatch is global (a class/module attribute swap, not
per-instance state), so it assumes one `Agent.run()` needing diagnostics at a time in this
process — which is how `eval.py` runs fixtures. It is not safe to use across *concurrent*
`Agent.run()` calls under one recorder.

## `eval.classify_finish()` (issue #6638)

`AgentHistoryList.status` comes back `'completed'` both when a run finished the task and when it
only finished because `run()` forced one last delivery turn after `max_steps`/`timeout` ran out
(see the docstring on `AgentHistoryList` in `browser_use/agent/views.py`). There is currently no
dedicated field distinguishing the two. `classify_finish()` infers it the only way the public API
allows right now: by comparing what the run actually used (`result.steps`, `result.duration_s`)
against the budget it was given, combined with whether the agent itself reported a clean success:

```python
def classify_finish(result, max_steps, timeout) -> str:  # 'natural' | 'budget_forced' | 'error'
	if result.status in ('max_steps', 'timeout'):
		return 'budget_forced'          # even the forced delivery turn produced nothing
	if result.status != 'completed':
		return 'error'
	hit_budget = result.steps >= max_steps or result.duration_s >= timeout
	return 'budget_forced' if hit_budget and result.success is not True else 'natural'
```

`fixtures/slow_budget.html` is a 24-step wizard; `eval.py` deliberately gives it a 4-step / 20-second
budget (`TIGHT_BUDGETS`), so this path runs on every `make eval` rather than depending on luck.

## Running it

```bash
make install   # uv sync
make test      # offline, deterministic, no API key — see "testing without a key" below
make eval      # needs one real provider key — see below
```

### A sample `make eval` table

```
fixture      success  steps  finish          agent cost  total cost  judge path
-----------  -------  -----  --------------  ----------  ----------  ----------
form         yes      3      natural         $0.0021     $0.0028     cached
deep_dom     yes      5      natural         $0.0034     $0.0041     cached
modal        yes      4      natural         $0.0029     $0.0036     cached
slow_budget  no       4      budget_forced   $0.0018     $0.0018     disabled
decoy        yes      3      natural         $0.0022     $0.0030     cached
```

(Real numbers depend on the model you point it at; `slow_budget`'s `judge path` is `disabled`
in this example because `Agent(judge=True)` only judges runs that took at least one step and
built a model — see `_judge()`'s own guard clause, mirrored in `JudgeDiagnosticsRecorder`'s
`'skipped'` outcome for the case where it *did* take steps but still didn't run.)

### Running a real demo (needs an API key — not run by the test suite)

`make eval` builds an `Agent` against a real LLM and a real (local, headless) Chromium browser.
Set exactly one of these in `.env` (copy `.env.example`) or your shell — browser-use bundles
OpenAI, Anthropic and Google support, so `eval.py` never hardcodes a provider:

```
OPENAI_API_KEY=...      # or
ANTHROPIC_API_KEY=...   # or
GOOGLE_API_KEY=...      # or GEMINI_API_KEY=...
```

This has not been run against a live key as part of building this repo — the gap is real and
explicit, not glossed over: **a live `make eval` run, and the real cost/step numbers it would
print, still need to be demonstrated separately with an actual key.** Everything else (fixtures,
server, deterministic verifiers, both instrumentation layers, and the CLI wiring in `eval.py`) is
built and tested.

### Testing without a key

None of `tests/` calls a model provider, needs a browser, or costs anything to run:

- `tests/test_fixture_*.py` (5 files, one per fixture) exercise `verify/*.py` directly against
  representative fixture reports (the same JSON shape the real fixture's JS sends), covering both
  the deterministic-success and deterministic-failure cases, plus the "no report arrived, fall
  back to the judge" path.
- `tests/test_fixture_server.py` starts the real `FixtureServer` and does plain HTTP requests
  against it (static file serving, the report round trip) — still no browser.
- `tests/test_judge_diagnostics.py` runs browser-use's real, unmodified `Agent._judge()` against
  a minimal duck-typed stand-in for `Agent`, with `judge_cached`/`judge_run` themselves
  monkeypatched to scripted fakes — the same idea as browser-use's own `FunctionModel` (see its
  `AGENTS.md`), one level up: instead of faking the agent's model, this fakes the judge's model.
- `tests/test_eval_entrypoint.py` runs `eval.main()` end to end with an injected fake `Agent`
  class and a fake `llm`, proving the CLI wiring (argument parsing, starting the fixture server,
  calling `verify()`, printing the table, the exit code) works — `make eval`'s actual entry point,
  minus the real agent loop.

```bash
make test
# or: uv run pytest -v
```

**One thing the test suite deliberately does not do**, stated plainly rather than implied: it does
not drive a real `Agent.run()` against a real headless Chrome with a scripted `FunctionModel`, the
way browser-use's own `tests/ci/` suite does. Doing that faithfully means reproducing
browser-use's own REPL-worker + `browser-harness` daemon test infrastructure (see
`tests/ci/conftest.py` in browser-use itself), which is substantial, private-API-shaped machinery
that is out of scope for this harness to re-implement. Instead, the fixture tests validate the
*contract* (the JSON report shape each fixture promises to send, and what each verifier does with
it) directly, and the judge tests validate the *real* `Agent._judge()` method offline by faking
only its two model-calling dependencies. A live `make eval` run is what exercises the real browser
+ real agent path end to end, and that's the one piece that needs a key (see above).

## Layout

```
fixtures/            5 self-contained HTML fixtures + server.py (static files + JSON report endpoint)
verify/              one deterministic checker per fixture, base.py's verify() dispatches + falls back to the judge
judge_diagnostics.py local shim recovering judge outcome/path/usage/cost before browser-use merges them (#6641)
eval.py              `make eval`'s entry point: classify_finish() (#6638) lives here too
tests/               5 fixture regression tests + server + judge_diagnostics + eval entrypoint tests
```
