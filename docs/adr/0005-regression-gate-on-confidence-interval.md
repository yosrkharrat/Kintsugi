# 0005. The eval gate fails on a significant drop, not a fixed one

Date: 2026-11-29 · Status: accepted. How CI gets its verdicts changed on
2026-12-30, see the end

## Context

CI scores the 43 captured runs and should fail a change that makes the agent
quote logs less faithfully. The design doc first set the rule at "a drop of
more than 3 points in citation rate". The baseline is 44 verified of 48
citations (92%). At 48 citations one citation is 2 points, so a 3-point rule
fails on a difference of two quotes, which a re-run of an unchanged prompt
can produce.

## Decision

`ci-triage gate` (`src/ci_triage/gate.py`) compares an eval report with a
committed baseline (`regression/baseline.json`) and fails when:

1. the baseline rate lies above the new rate's 95% Wilson interval. Against
   44/48, a sweep of 48 citations fails at 40 or fewer (83%);
2. any confident verdict that would be auto-posted rests on a quote the log
   does not contain (no tolerance);
3. the sweep stopped early or answered fewer fixtures than the baseline
   requires (a subset proves nothing either way).

The verdict cache is keyed on a hash of every model input and is restored in
CI, so a change that leaves the prompt, the log reduction and the model alone
re-scores for free; one that changes them pays for exactly the fixtures it
changed.

## Alternatives

- **Fixed threshold (3 points).** Simple, and flaky at this sample size.
- **Run the sweep several times and average.** Cuts noise, multiplies cost,
  and the free tier allows about ten triages a day.

## Consequences

- The gate catches a drop of about 9 points, not 3. Smaller regressions need
  a larger corpus to see; the design doc's plan to add captured runs weekly is
  what tightens it.
- The existing 120b report does not pass: that sweep was stopped by the daily
  quota after 28 fixtures. The gate needs a paid model key in CI.
- Category accuracy, latency and cost per run are reported by the eval but
  not gated yet.

## Changed 2026-12-30: CI scores committed verdicts

The rule above stands. What it ran on did not work. The corpus was to come from
a cloud bucket, and no cloud is available (0012); a cold cache was to be filled
by a model, and the default one, Groq's free tier, answers about ten fixtures a
day. The job was skipped from the day it was written.

Now the job calls no model and no cloud:

- **The verdicts of the baseline sweep are in git**, under
  `regression/verdicts/`: 43 files, 172 KB, in the form the cache writes.
  The verdicts were already public in the sweep's report; what is new is the
  list of what the agent read, which is job names and counts. What is said above
  about restoring the cache in CI, and about a paid model key, no longer holds.
- **The corpus comes from a release asset** of this repository,
  `corpus.tar.gz`, read with the workflow's own token. The repository variable
  `CI_TRIAGE_CORPUS_RELEASE` holds the release's tag, and the job is skipped
  while it is unset. Whether these logs may be published is undecided.
- **`ci-triage baseline` records a sweep**: report, verdicts and entry
  together, from the cache. It refuses a sweep that is not whole.

A change that leaves the model's inputs alone is scored in under a minute,
the citation check and the routing included. One that changes them finds no
verdict for the fixtures it touched (all 43, for a prompt change), and fails
with "only N fixtures answered" until its author sweeps the corpus (about $0.13 on OpenRouter) and commits the result in the same pull
request.

What this costs:

- Such a pull request is judged against the baseline it brings. A worse agent
  with an honest baseline passes, so the change to `baseline.json` has to be
  read in review. `ci-triage baseline` judges the new sweep against the entry
  it replaces and prints the result.
- The verdicts are taken on trust. Nothing in CI shows that a model wrote
  them, only that their quotes are in the logs.
- One model is gated, the one whose verdicts are committed. The Groq entry
  stays in `baseline.json` and has no verdicts beside it.
- A pull request from a fork is expected to be skipped, because GitHub is not
  expected to show its run this repository's variables. This has not been
  tried here. The job itself needs no secret, so with the tag written in
  `ci.yml` instead of a variable it would run for forks too.
