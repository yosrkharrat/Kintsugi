# 0016. The SQLite engine is frozen; new features go to Temporal only

Date: 2026-12-30 · Status: proposed. Takes effect when Yosr merges it.

## Context

The service has two engines. The SQLite one is v1 (`service.py` and
`store.py`); the Temporal one (`temporal/`) was built to replace it (0002).
Both are still alive, and both are tested. That has a price that grows:
delegation (0015) and the reviewer's edit of a verdict were each built twice,
once per engine.

The work has already moved. The local stack (0012), the Docker image and the
Terraform all start `ci-triage serve --engine temporal`. What still starts the
SQLite engine is its tests, the chaos harness, and whoever runs
`ci-triage serve` with no option.

It still earns a place, for two things. The chaos reports measure Temporal
against it, so it is what the numbers in [TEMPORAL.md](../../TEMPORAL.md) are
compared with. And it is the only way to run the service as one process, with
no Temporal server.

The code did not show which engine was the old one. `temporal/` imported the
posting rule, the comment, the settings and the GitHub calls from
`ci_triage.service`, the module it replaces.

## Decision

- **The SQLite engine stays, as v1 and as the chaos baseline, and is frozen.**
  Its tests stay and must pass. It gets fixes for bugs and security, and no
  new features.
- **New features go to the Temporal engine only.** When one changes a function
  both engines call, the SQLite engine keeps behaving as it did.
- **What both engines use lives in neither.** `temporal/` no longer imports
  `ci_triage.service`, and `tests/test_engines.py` keeps it so:

  | module | holds |
  | --- | --- |
  | `comment.py` | the comments on a pull request, and `decide`, the posting rule |
  | `fixrun.py` | which runs belong to a fix, and the judgement of each |
  | `pipeline.py` | `Settings`, and `GitHubPipeline`: GitHub, the agent, the planner, the sandbox |
  | `webhook.py` | the signature check, the event, and which conclusions are worth a triage |

  The review request's shape joined the token check in `api.py`. `service.py`
  keeps the SQLite worker, the review functions and its HTTP app. The code
  moved as it was, with no change in behaviour.
- **It can be removed once a deployed stack exists.** That is a decision of
  its own, with its own record.

## Alternatives

- **Keep building on both.** Every feature costs twice, in code and in tests,
  for an engine no deployment uses.
- **Remove the SQLite engine now.** Less code to keep green. But running the
  service at all would then need a Temporal server, and there is no deployed
  one; the chaos baseline and the README's data-model section would describe
  code that is gone.

## Consequences

- The engines will drift apart. A feature of the Temporal engine is missing on
  the other, and the dashboard, which reads either, has to live with that.
- About 1,850 lines of v1 (`service.py` and `store.py`), and their tests, are
  still kept green.
- `ci-triage serve` still starts the SQLite engine by default. Changing the
  default is a change in behaviour, and is left for the removal.
- Removal is smaller but not free. The status enums that both engines and the
  dashboard's API use (`Status`, `DelegationStatus`) are still in `store.py`
  and would have to move first.
- Records from before this one name `service.judge_fix_run` and
  `service.fix_workflow_outcome` (0015); they are in `fixrun.py` now.
