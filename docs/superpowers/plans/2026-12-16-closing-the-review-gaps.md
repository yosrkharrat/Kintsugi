# Closing the gaps from the 16 Dec 2026 review

A review of the whole project on 16 Dec 2026 found the gaps below. The README's
numbers were brought up to the 14 Dec sweep the same day; this plan covers the
rest. It is a roadmap, not one implementation plan: the items are independent,
and each can be done, reviewed and merged on its own branch. Items 1, 4 and 6
are specified closely enough to implement from this page. Items 2 and 3 start
with a decision only Yosr can take, and get their own plan once it is taken.

| # | gap | size | needs from Yosr first |
| --- | --- | --- | --- |
| 0 | The corpus exists only on one disk, and GitHub is deleting the originals | 10 minutes | where the copy goes |
| 1 | Model-written text is posted to GitHub as raw Markdown | half a day | nothing |
| 2 | The regression gate has never run in CI | one day | whether the corpus may be public |
| 3 | Every service feature is built twice, once per engine | decision, then half a day | which engine |
| 4 | A limit of Groq's free tier caps what the agent reads on every provider | half a day, plus two sweeps | an OK for about $0.50 |
| 5 | Every score is in-sample | an hour, plus cents per new run | whether the five parked runs are used |
| 6 | Small fixes | an hour or two | which branches and files to delete |
| 7 | Accuracy and calibration have no number | blocked on labels | labels, when labelling resumes |

Suggested order: 0 today, then 1, 6, 2, 4, 5. Item 3 can be decided at any
time and costs more the longer it waits.

## Progress, 16 Dec 2026

Committed locally, on branches cut from `main`, not pushed:

- **Item 1**, branch `inert-prose` (4 commits). Done except its last check: a
  comment posted on ci-triage-demo, to see that GitHub itself notifies and
  links nothing. Three things differ from the text below. There are four
  functions, not one (`inert`, `inert_line` for a field inside a line, `code`,
  `fenced`). A reviewer's edit is made inert too: an edit starts from the
  model's words. And a table the model writes no longer renders as a table,
  because a table cuts code spans at `|`. `scripts/fuzz_prose.py` re-checks the
  whole thing against cmark-gfm.
- **Item 6**, branch `small-fixes` (4 commits): the test timeout, the container
  test's skip, 34 tests for the dashboard helpers with a CI step, and the
  gate docstring. Left for Yosr's word: `ruff format`, and the housekeeping.

Not started: 0, 2, 3, 4, 5, each waiting on the decision named in the table.

Found while doing item 1 and not fixed:

- `GitHubClient.find_comment` does not check who wrote a comment. Anyone can
  post a comment that opens with a ci-triage marker, and the service will
  edit that comment instead of posting its own. Fixed on 30 Dec, branch
  `comment-author-check`.
- `examples/ci-triage-fix.yml` prints Claude's last message into the fix
  workflow's job summary as it comes.
- Commit SHAs and a repository's custom autolinks (`JIRA-123`) are still
  linked by GitHub. Neither notifies anyone.

## Rules that hold for every item

- Labels are written by a person, with `ci-triage label`. No item here
  proposes, writes or infers a label.
- Anything that calls a paid model is quoted first and waits for an OK. The
  figure used below is the one measured on 10 Dec: about $0.003 for one
  diagnosis by `gpt-oss-120b` on OpenRouter, so about $0.13 for the 43
  fixtures.
- A change to what the model is shown (prompt, excerpts, tool budgets) changes
  the verdict cache keys. It is not finished until the corpus has been swept
  again and `regression/baseline.json` records the new numbers with their
  prompt version.
- One branch and one pull request per item. Commits carry no Co-Authored-By
  line.
- The local stack is started by Yosr (`scripts/local_up.py`), never by an
  agent.

## 0. Keep a second copy of the corpus

**Why.** GitHub deletes a run's logs 90 days after the run. On 16 Dec the logs
of `airflow__32529760720` (run of 21 Aug) and `prefect__33784290671` (3 Sep)
answered `410 Gone`; `pandas__35489338041` (20 Sep) still answered 200 and will
stop within days. 13 of the 43 runs are already older than 90 days, and the
other 30 follow as they age. For those 13, `fixtures/` on this Mac is already
the only copy, and every number in the README depends on it.

**Change.** One archive, kept somewhere that is not this disk:

```bash
tar -czf corpus-2026-12-16.tar.gz \
    --exclude='Ant-Media-Server__*' --exclude='erigon__*' \
    --exclude='llvm-project__*' --exclude='radius__*' --exclude='spiceai__*' \
    fixtures
```

It is 99 MB compressed (measured). The five excluded captures are the parked
ones; they are from December and can still be fetched. Archive them too if
that is simpler.

**Needs from Yosr.** Where it goes. If item 2 is decided in favour of a public
release asset, that upload is also this backup.

**Done when** the archive exists off this Mac and `tar -tzf` lists 43
`run.json` files.

## 1. Make model-written text inert before it reaches GitHub

**Why.** Log quotes are fenced in the PR comment, but the model's own prose is
not: `render_comment` writes `summary`, each citation's `why` and `job_name`,
`reasoning`, `suggested_fix` and the trail straight into Markdown
(`src/ci_triage/service.py`, `render_comment`). The model writes that prose
after reading a log, and on a pull request from a fork the log, the job names
and the diff are written by a stranger. A log line that talks the model into
writing `@some-org/team`, `other/repo#12` or a link gets it posted under the
installation's name: a mention notifies people, and a cross-reference leaves a
backlink in someone else's repository. `<!-- ci-triage run:N -->` in the prose
would also plant another run's marker in the comment. The same holds for the
delegation comment (`render_note`: the planner's blocker, the plan's steps,
what Claude concluded) and the Action's job summary (`action.render_summary`).

The citation check does not cover this. It proves a quote is in the log; it
says nothing about the sentences around it.

**Change.** A new module, `src/ci_triage/prose.py`, with one pure function:

```python
def inert(text: str) -> str:
    """`text` as GitHub will show it, with nothing in it that GitHub acts on."""
```

Outside code spans and fenced blocks:

| in the text | becomes | so that |
| --- | --- | --- |
| `<` | `&lt;` | no raw HTML, no HTML comment, no forged marker |
| `[` and `]` | `\[` and `\]` | no link and no image |
| `@name`, `@org/team` | the same text in a code span | no mention, no notification |
| `#12`, `GH-12`, `owner/repo#12` | the same text in a code span | no cross-reference |
| `http://…`, `https://…`, `www.…` | the same text in a code span | no autolink |
| a backtick with no partner | `` \` `` | the rest of the comment is not swallowed |

Inside a code span or a fenced block nothing changes: GitHub links nothing
there. A fence the text leaves open is closed at the end of the field.

Apply it where model text or stranger-written names are placed in a body:

- `service.render_comment`: `summary`, `ev.why`, `ev.job_name`, `reasoning`,
  `suggested_fix`, each trail line. A field a reviewer edited (`edit.changes(v)`
  names them) is left as the reviewer wrote it, and so is the reviewer's name.
- `service.render_note` and `planner.render_plan`: `detail` and every plan
  field.
- `action.render_summary`: the same verdict fields.

Quotes stay as they are: they are already fenced by `_fence`.

**Tests** (`tests/test_prose.py`, then one each in `tests/test_service.py` and
`tests/test_action.py`):

- `test_a_mention_becomes_code`: `inert("ping @octocat and @acme/core")` has no
  `@` outside backticks.
- `test_a_cross_reference_becomes_code`: `#12`, `GH-12` and `acme/app#12`.
- `test_a_link_and_an_image_do_not_render`: `[x](http://e.vil)` and
  `![x](http://e.vil/a.png)` come back with escaped brackets and the URL in
  code.
- `test_html_and_a_forged_marker_are_escaped`: `<img src=x>` and
  `<!-- ci-triage run:1 -->` contain no `<`.
- `test_code_the_model_wrote_is_left_alone`: `` "`pip install -e .` failed" ``
  is returned unchanged, and so is a fenced block.
- `test_an_open_fence_is_closed` and `test_a_lone_backtick_is_escaped`.
- `test_inert_twice_is_inert_once`: `inert(inert(t)) == inert(t)` for each
  case above. A comment is re-rendered on every retry.
- `test_a_comment_carries_exactly_one_marker`: a verdict whose summary holds
  another run's marker renders with `comment_marker(run.id)` once and no other
  `<!--`.
- `test_a_reviewers_edit_is_posted_as_written`: an edited summary containing
  `@octocat` keeps its mention; the unedited `reasoning` beside it does not.

**Watch for.** `render_comment` runs inside the Temporal workflow. It stays
pure, so the workflow's commands do not change, but run
`tests/test_temporal_replay.py` and, if the recorded history no longer
replays, put the call behind `workflow.patched("inert-prose")`.

**Done when** the tests pass, and a comment posted on ci-triage-demo from a run
whose log prints `@yosrkharrat see #1 https://example.com` shows all three as
plain code: no notification, no backlink on #1.

## 2. Run the regression gate in CI, with no cloud and no model key

**Why.** The `regression-gate` job in `.github/workflows/ci.yml` is skipped
unless `CI_TRIAGE_CORPUS_BUCKET` is set, and no cloud is available (ADR 0012),
so the gate has judged nothing since it was written. Its default model is also
the Groq free tier, which answers about ten fixtures a day: a cold cache could
never finish a sweep of 43 inside one CI run.

**Change.** Make the gate a re-scoring of verdicts that are checked in.

1. The corpus comes from a GitHub release asset instead of a bucket:
   `gh release download corpus-v1 --pattern corpus.tar.gz` and `tar xz`.
2. The verdicts of the baseline sweep are committed under
   `regression/verdicts/` (43 small JSON files, the same files the cache
   writes). The job sets `CI_TRIAGE_CACHE=regression/verdicts`.
3. The job runs `ci-triage eval --cached-only --model "$GATE_MODEL" --json
   gate-report.json`, then `ci-triage gate`. No key, no `actions/cache`, no
   OIDC.
4. `GATE_MODEL` defaults to `openrouter:openai/gpt-oss-120b`, the model the
   current baseline was recorded on.

What this buys: a pull request that leaves the model's inputs alone is
re-scored for free in seconds, including any change to the citation check or
the routing. One that changes the prompt, the excerpts or a budget finds no
verdict under its new keys, the report shows fewer than `min_answered`
fixtures, and the gate fails with that reason. The author then sweeps locally
(about $0.13), and commits the new verdicts, the report and the baseline entry
in the same pull request. That is ADR 0014's rule, enforced by CI instead of
by memory.

Also in this item: `gate.py`'s docstring still describes the 44 / 48 baseline.
At 88 / 90 the gate fails at 85 verified or fewer (the Wilson interval of
85 / 90 tops out at 97.6%, under the baseline's 97.8%).

**Needs from Yosr.** Whether the corpus may be a public release asset. The
logs are public CI output of open-source repositories, with one exception to
check: the two `sweep` captures come from `Agence-OOO/sweep`. One already has
its logs in git; the other's would become public with the archive, or it can
be left out and `min_answered` set to 42. The alternative is a private
repository holding the archive and a read-only deploy key in this repo's
secrets: more plumbing, and fork pull requests still skip the job.

**Open, for this item's own plan.** How stale files leave
`regression/verdicts/` (the sweep should write only the keys it used), and a
`ci-triage baseline` command that records verdicts, report and baseline entry
together so they cannot disagree.

**Done when** the job runs on a pull request that touches only docs and
passes, and a pull request that adds a word to `INSTRUCTIONS` fails it with
"only 0 fixtures answered".

## 3. Decide which engine carries new work

**Why.** There are two services. The SQLite one (`service.py`, 1,710 lines,
and `store.py`) and the Temporal one (`temporal/`). ADR 0002 says Temporal
replaces the SQLite queue, but both are alive, and delegation (#10) and the
review edit (#15) were each built on both. `temporal/workflow.py` imports
`render_comment`, `decide` and `comment_marker` from the service it replaces.

**Options.**

| | what it means | cost |
| --- | --- | --- |
| A. Keep both | every feature twice, as today | grows with every feature |
| B. Temporal only | delete the SQLite worker, `store.py` and their tests | `ci-triage serve` then needs a Temporal server; the README's data-model section and the chaos baseline lose their subject |
| C. Freeze SQLite | it stays, tested, as v1 and as the chaos baseline; new features go to Temporal only | a few hundred lines of v1 kept green |

**Recommended: C now, B once a deployed stack exists.** The local stack, the
dashboard and delegation already run on Temporal. The SQLite engine still earns
its place as the baseline every chaos report is measured against, and as the
only way to run the service without a Temporal server.

**If C is chosen**, record it as ADR 0016 and make one mechanical change, with
no behaviour change and no test edited except for imports:

- `src/ci_triage/comment.py`: `comment_marker`, `_fence`, `render_comment`,
  `decide`, `AUTO_REVIEWER`, `delegation_marker`, `render_note`.
- `src/ci_triage/fixrun.py`: `is_fix_run`, `FixWorkflowOutcome`,
  `fix_workflow_outcome`, `FixJudgement`, `judge_fix_run`.
- `service.py` and `temporal/` import from those. `service.py` keeps the
  SQLite worker, the review functions and the HTTP app, and its docstring says
  it is frozen.

**Done when** nothing under `temporal/` imports `ci_triage.service`, and the
test suite passes unchanged.

## 4. Size the tool budgets to the provider

**Why.** `tools.LOG_CHARS` (8,000), `DIFF_CHARS` (4,000) and `RUN_CHARS`
(13,000) were sized so a request fits Groq's free-tier cap of 8,000 tokens.
They apply to every provider. In the 14 Dec sweep on OpenRouter, where that
cap does not exist, 12 of the 42 verdicts in the cache came from a run in
which a tool call was refused (7) or cut short (5) because the run's budget
was spent. The agent answered those with part of the log withheld for a reason
that no longer applied.

**Change.**

```python
@dataclass(frozen=True)
class Budgets:
    log_chars: int
    diff_chars: int
    run_chars: int

def budgets_for(model: str) -> Budgets: ...
```

in `tools.py`. `groq:` keeps today's three values exactly, so every Groq
cache key stays valid. Every other provider gets larger ones, chosen by
measurement: start at 24,000 / 12,000 / 60,000. `TriageContext` takes a
`Budgets`, and the three constructions in `agent.py` (`triage`, `is_answered`,
`awaits_repair`) and the one in `api.py`'s stream pass
`budgets_for(model)`. `get_diff`'s default size comes from the context's
budgets, not from the module constant.

**Tests** (`tests/test_tools.py`):

- `test_groq_keeps_the_free_tier_budgets`: `budgets_for("groq:openai/gpt-oss-120b")
  == Budgets(8_000, 4_000, 13_000)`.
- `test_another_provider_is_given_more`: each field larger for
  `openrouter:openai/gpt-oss-120b` and `anthropic:claude-sonnet-5-5`.
- `test_the_cache_key_follows_the_budget`: the same fixture under the two
  models' budgets has different keys.
- `test_a_second_log_call_fits_under_the_larger_budget`: on a capture whose
  default view and one named job overflow 13,000 characters, the second call
  returns log text, not "Not shown:".

**Measure.** Sweep the corpus at the new budgets and compare with the 14 Dec
report: runs limited by the budget (12 now, the target is 0), first-answer
citation rate (76 / 89 now), tokens per fixture (23k now). Then record the
baseline. This shows the agent is no longer answering from a partial view. It
cannot show the diagnoses got better: that needs labels (item 7).

**Cost.** Two sweeps at most, one to choose the values and one to record:
about $0.13 each at today's budgets, more with larger ones, so allow $0.50 in
all. Quote the real estimate and ask before each.

**Done when** the baseline entry for OpenRouter carries the new prompt version
and the sweep reports no budget-limited run.

## 5. Get one number that is not in-sample

**Why.** The prompt, the excerpt anchors and the repair hints were all written
while reading failures from the 43 fixtures that score them. The three changes
between the 13 Dec and 14 Dec sweeps (`dca0ea4`, `b1851bf`, `987e08c`) are
examples: each answers a citation failure seen in the first of those sweeps.
98% is how well the agent does on runs it was tuned on.

**Change.** A rule, and a file to hold its results.

- A newly captured run is scored once, with the current agent, before anyone
  reads its verdict to change anything:
  `ci-triage eval <fixture> --json <file>`.
- That first score is appended to `reports/first-contact.jsonl`: fixture,
  prompt version, code version, first-answer and repaired citation counts,
  whether every citation held. It is never rewritten.
- After that the run joins the corpus and may be tuned on like the rest.

The citation rate over that file is the out-of-sample number, and it grows
with the corpus at about $0.003 a run. It needs no labels.

**Needs from Yosr.** The five captures of 15 Dec (`erigon`, `Ant-Media-Server`,
`radius`, `llvm-project`, `spiceai`) are parked and have never been shown to
the model. They are the natural first five, and they are Go, Java, C++ and
Rust where the corpus is almost all Python. Using them here costs about $0.02
and does not need their labels, but they were parked on purpose: say whether
this is in scope before anything runs on them.

**Done when** `reports/first-contact.jsonl` exists with its first entries and
the README reports its rate beside the in-sample one.

## 6. Small fixes

Each is its own commit; none changes behaviour.

- **The Docker test fails when the daemon is down.**
  `tests/test_sandbox.py::test_reproduces_inside_a_real_container` skips only
  when `docker` is not installed. Skip when `docker info` exits non-zero too,
  except when `CI` is set: there it must run or fail, never skip quietly.
- **A hung workflow test hangs the suite.** Add `pytest-timeout` to the dev
  group and `timeout = 120` under `[tool.pytest.ini_options]`. The
  hand-written 30 s wait in `tests/test_temporal_delegation.py` can stay.
- **Formatting is not enforced.** `ruff format --check .` would rewrite 64
  files. Either adopt it (one commit that formats everything, its hash in
  `.git-blame-ignore-revs`, and `ruff format --check src tests` in CI), or
  write in `pyproject.toml` that the code is formatted by hand. Do it when no
  feature branch is open: it touches most files.
- **The dashboard has no tests.** CI type-checks, lints and builds it. Add
  `vitest` and test the pure helpers only, which is where its logic is:
  `lib/progress.ts` (`runTrack`, `isMoving`), `lib/failures.ts` (`fixState`,
  `needsYou`, `repoHealth`, `timeAgo`) and `lib/model-errors.ts`
  (`explainModelError`). One `pnpm test` step in the `dashboard` job.
- **Housekeeping, on Yosr's word only.** Twenty local branches are merged into
  `main` (`agent-versions` … `temporal-rebuild`), with their remotes. PR #6
  (Azure) has been open since 1 Dec, and `azure-deploy` holds ADR 0011.
  `HANDOFF.md` says to delete it once read. `reports/bare-claude-code/` and
  `reports/eval-gemini-3.5-flash.json` are neither committed nor ignored.

## 7. Blocked on labels

Two things the review found cannot be fixed by code.

- **Accuracy.** Three fixtures are labelled. The 14 Dec sweep got all three
  right; the 95% interval of 3 / 3 is 44% to 100%.
- **Calibration.** Every confidence in that sweep is 0.78 or higher, so the
  0.70 threshold held nothing back, and the threshold sweep in the report
  (13 auto-posts at 0.5, 0.6, 0.7 and 0.8) cannot say where it should sit.
  With labels, the same table already reports how many auto-posts were
  correct at each threshold.

Labelling is paused. When it resumes, the eval reports both without any code
change, and the README's "not accuracy" caveat can be replaced by a number.
The harness side is ready: `ci-triage inspect <fixture> --logs`, then
`ci-triage label`.

## Not in this plan

- The deployed stack. The Terraform has never been applied, and ADR 0012 says
  why: no cloud is available. Nothing here depends on it once item 2 moves the
  gate off the bucket.
- Sandbox egress allowlist, Terraform from CI, worker versioning: already
  listed under "Not built yet" in `docs/system-design.md`.
