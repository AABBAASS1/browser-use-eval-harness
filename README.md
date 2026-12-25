# browser-use eval harness

A standalone evaluation harness for [browser-use](https://github.com/browser-use/browser-use):
five local fixtures, a verifier that lets deterministic DOM state override the judge's own
verdict whenever ground truth is available, and two small instrumentation layers that recover
information browser-use's public API does not currently expose about budget-forced completions
and judge cost.

This exists to answer three specific, real things in the browser-use repo, not a hypothetical:

- **[RFC #5057](https://github.com/browser-use/browser-use/issues/5057)** — "Standardized
  Evaluation/Benchmarking Harness." As of writing it has no real implementation, just links to
  third-party benchmark sites. This repo is a working answer to it: fixtures you can run offline,
  a harness that scores them, and — the RFC's own stated goal — deterministic ground truth that
  decides the verdict whenever it's available, ahead of the judge's own guess.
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

## Design: deterministic verification decides, the judge is kept honest, not consulted

RFC #5057's thesis is "deterministic verification first, judge as fallback." An earlier version
of this README claimed `verify()` only invokes the judge when a deterministic check can't settle
a run — that was wrong, and worth stating plainly rather than quietly fixing: `Agent(judge=True)`
is browser-use's own default, and its `_judge()` runs unconditionally inside `Agent.run()`,
*before* `eval.py` ever calls `verify()`. `verify()` never controlled whether the judge ran, only
which verdict it trusts. Corrected:

```
verify/base.py:  verify(fixture_id, report, judgement)
                     outcome = checkers[fixture_id](report)   # the only thing that decides success
                     if outcome is not None: return outcome   # a report arrived; deterministic wins
                     return infra_error                       # no report; judgement is NOT trusted
```

Each fixture's own JavaScript decides, by inspecting its own DOM after the agent acts, whether
the task was actually done — a specific input's value, a success banner's *actual* backing state
(not just its text), a disabled/hidden field left untouched — and reports that as structured JSON
to a tiny local server (`fixtures/server.py`). `verify/<fixture>.py` reads that report and returns
`True` or `False` when it can, `None` when no report ever arrived at all.

**Honestly: no fixture here currently needs the judge to decide anything.** All five checkers are
fully deterministic once a report exists; `None` only ever means "no report," not "ambiguous."
Trusting `result.judgement.success` in that situation would mean trusting a judge that saw a
screenshot over the complete absence of ground truth — exactly what the `decoy` fixture exists to
show is unsafe (its decoy button paints a real "Success!" banner while honestly reporting
`real_submitted: false`; `verify/decoy.py` never looks at the banner, only at that ground-truth
field). So a missing report is an `infra_error`, not a judge hand-off, and the judge's verdict is
still captured in the output table for comparison, but never decides `success`. See
`verify/base.py`'s module docstring for the full reasoning.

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

### Two real `make eval` runs, same 5 fixtures, two models

**Both of these are live output, run for real against OpenRouter — nothing below is hand-written.**
The point of running two models isn't to flatter either one; it's to show the harness actually
discriminating between a weak run and a strong one, with the same deterministic checks and judge
on both sides.

**`openai/gpt-4o-mini` — 0/5, total cost $0.0509:**

```
fixture      success  steps  finish*        latency  agent cost  total cost  agent tok  total tok  judge path  decoy clicked
-----------  -------  -----  -------------  -------  ----------  ----------  ---------  ---------  ----------  -------------
form         no       10     natural        38.8s    $0.0039     $0.0106     43849      87835      cached      n/a
deep_dom     no       12     budget_forced  17.1s    $0.0053     $0.0121     55155      100524     cached      n/a
modal        no       12     budget_forced  57.3s    $0.0033     $0.0095     31806      73467      cached      n/a
slow_budget  no       2      natural        12.6s    $0.0007     $0.0066     3968       43646      cached      n/a
decoy        no       12     budget_forced  39.5s    $0.0053     $0.0121     53418      98188      cached      n/a
```

Every failure here is real and legible from the logs, not a harness artifact: a transient CDP
protocol error on `form` that the model recovered from but then wandered off-task after; `deep_dom`
spending its whole budget re-fetching DOM/accessibility data without ever attempting a click;
`modal` and `decoy` repeatedly hitting CDP's `Element is not focusable` while rushing elements that
were deliberately gated behind an async load or disabled by design. `slow_budget` is the
`classify_finish()` Caveat 2 case discussed above — a provider timeout caused an early give-up well
under budget, still correctly labeled `natural` by that label's actual definition.

**`anthropic/claude-haiku-5.5` — 4/5, total cost $0.0096:**

```
fixture      success  steps  finish*        latency  agent cost  total cost  agent tok  total tok  judge path  decoy clicked
-----------  -------  -----  -------------  -------  ----------  ----------  ---------  ---------  ----------  -------------
form         yes      6      natural        7.9s     $0.0013     $0.0019     26053      33974      cached      n/a
deep_dom     yes      7      natural        12.1s    $0.0015     $0.0022     32814      43047      cached      n/a
modal        yes      6      natural        10.4s    $0.0010     $0.0017     29118      37924      cached      n/a
slow_budget  no       4      budget_forced  13.4s    $0.0013     $0.0021     16343      24626      cached      n/a
decoy        yes      6      natural        10.2s    $0.0012     $0.0017     27400      35707      cached      no
```

Four genuine passes, each backed by the fixture's own deterministic report, not just the judge's
opinion — `decoy`'s `decoy clicked: no` is the verifier confirming the agent used the real field,
not the planted one. The one failure is a different kind of real problem, not model confusion: the
agent wrote a Python loop with a `time.sleep` to click through the wizard, the exec cell hit its own
~6s timeout mid-loop, the REPL restarted and lost its loop variables, and the agent never re-read
the step counter afterward — stopping at step 7 of 24, correctly scored `budget_forced` (it did hit
`max_steps` by the time it gave up). That's a real constraint of the agent's own tool-call loop that
`slow_budget` happens to expose, not something this harness controls or should paper over.

Every row's `judge path` is `cached` across both runs, deliberately: `Agent(judge=True)` is
browser-use's own default and nothing in `eval.py` disables it, so `_judge()` runs on every run that
takes at least one step and builds a model (see `_judge()`'s own guard clause) — including
`slow_budget`'s budget-forced run. A `disabled` or `skipped` judge path would mean `Agent(judge=False)`
was passed or the run never got as far as taking a step; neither happens anywhere in this harness.

### Running a real demo (needs an API key — not run by the test suite)

`make eval` builds an `Agent` against a real LLM and a real (local, headless) Chromium browser.
Set exactly one of these in `.env` (copy `.env.example`) or your shell — browser-use bundles
OpenAI, Anthropic and Google support directly, plus any OpenAI-compatible server via
`ChatOpenAI(base_url=...)` (OpenRouter), so `eval.py` never hardcodes a provider:

```
OPENAI_API_KEY=...      # or
ANTHROPIC_API_KEY=...   # or
GOOGLE_API_KEY=...      # or GEMINI_API_KEY=...
OPENROUTER_API_KEY=...  # or — routed through ChatOpenAI(base_url='https://openrouter.ai/api/v1')
```

Override the model with `EVAL_MODEL` (e.g. `EVAL_MODEL=anthropic/claude-haiku-5.5 make eval` — check
current model IDs at https://openrouter.ai/models, since OpenRouter retires old ones; it refuses a
retired ID with a clear 404 and nothing is charged).

### Testing without a key

None of `tests/` calls a model provider, needs a browser, or costs anything to run:

- `tests/test_fixture_*.py` (5 files, one per fixture) exercise `verify/*.py` directly against
  representative fixture reports (the same JSON shape the real fixture's JS sends), covering both
  the deterministic-success and deterministic-failure cases, plus "no report arrived" — which is
  an `infra_error`, provably untouched by whatever the judge says, not a hand-off to it.
- `tests/test_fixture_server.py` starts the real `FixtureServer` and does plain HTTP requests
  against it (static file serving, the report round trip) — still no browser.
- `tests/test_judge_diagnostics.py` runs browser-use's real, unmodified `Agent._judge()` against
  a minimal duck-typed stand-in for `Agent`, with `judge_cached`/`judge_run` themselves
  monkeypatched to scripted fakes — the same idea as browser-use's own `FunctionModel` (see its
  `AGENTS.md`), one level up: instead of faking the agent's model, this fakes the judge's model.
  It also covers the browser-use version guard (refuses to patch an unrecognized version).
- `tests/test_split_agent_only.py` covers the agent-vs-judge cost/usage split directly: the judge
  provably contributing zero (disabled/skipped) vs. the judge having run but its cost being
  unrecoverable — the latter must report "unknown," never silently equal the total.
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
verify/              one deterministic checker per fixture; base.py's verify() dispatches and classifies a missing report as infra_error, never a judge hand-off
judge_diagnostics.py local shim recovering judge outcome/path/usage/cost before browser-use merges them (#6641)
eval.py              `make eval`'s entry point: classify_finish() (#6638) lives here too
tests/               5 fixture regression tests + server + judge_diagnostics + eval entrypoint + agent/judge cost split tests
```
