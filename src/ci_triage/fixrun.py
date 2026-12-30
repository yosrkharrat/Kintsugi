"""Following a fix: which runs belong to one, and what they say about it.

A delegation is judged from two kinds of run: the fix workflow's own, where
Claude pushed or did not, and the CI run on the commit it pushed. Both
judgements are here, with what a brief and a reproduction read off the capture
of the failing run. The Temporal activities and the frozen SQLite engine
(`service.py`, ADR 0016) call the same functions. What may be delegated, and
what counts as fixed job by job, is decided in `delegate.py`.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from ci_triage.delegate import allows_pins, changed_files, check_fixed
from ci_triage.github import RateLimited
from ci_triage.guard import GuardResult, guard
from ci_triage.models import WorkflowRun

if TYPE_CHECKING:
    from ci_triage.pipeline import Pipeline, Target

log = logging.getLogger("ci_triage.fixrun")

#: The annotation title the fix workflow gives Claude's final message.
CLAUDE_SAID = "What Claude concluded"

#: The `repository_dispatch` event type the fix workflow listens for.
DISPATCH_EVENT = "ci-triage-fix"

#: The fix workflow's own runs. Never triaged as a CI failure: a finished one
#: is judged as an attempt of the delegation its run name points to.
FIX_WORKFLOW = "ci-triage fix"


def is_fix_run(run: WorkflowRun) -> bool:
    """Whether `run` is the fix workflow's own run.

    By prefix, not equality: the workflow sets a `run-name:` carrying the fix
    branch, and GitHub then reports that run name in `name` as well as in
    `display_title`, so the bare workflow name matches neither.
    """
    return run.event == "repository_dispatch" and any(
        (t or "").startswith(FIX_WORKFLOW) for t in (run.name, run.display_title)
    )


def failing_setup(fixture: Path) -> str:
    """The setup a reproduction of this run's failing command replays first."""
    try:
        from ci_triage.tools import TriageContext

        return TriageContext(fixture).failing_setup()
    except Exception:
        log.debug("no failing setup for %s", fixture, exc_info=True)
        return ""


def brief_inputs(fixture: Path) -> tuple[str | None, list[str]]:
    """The failing command and the changed files, both read from the capture."""
    command: str | None = None
    try:
        from ci_triage.tools import TriageContext

        command = TriageContext(fixture).failing_command()
    except Exception:
        log.debug("no failing command for %s", fixture, exc_info=True)
    diff = fixture / "diff.patch"
    files = changed_files(diff.read_text(errors="replace")) if diff.exists() else []
    return command, files


@dataclass(frozen=True)
class FixWorkflowOutcome:
    """What a finished run of the fix workflow says about an attempt."""

    pushed: bool
    #: The fix branch's head, when Claude pushed.
    head: str | None = None
    #: The attempt's history entry, when it did not.
    entry: dict | None = None


def fix_workflow_outcome(
    pipeline: Pipeline, on: Target, run: WorkflowRun, *, fix_branch: str, before: str,
    attempt: int,
) -> FixWorkflowOutcome:
    """Judge a finished run of the fix workflow itself: shared by both engines.

    A success that moved the fix branch past `before` means Claude pushed, and
    the CI run on that commit decides. Anything else is a failed attempt, with
    Claude's own last words when the run left them.
    """
    if run.conclusion == "success":
        head = pipeline.branch_head(on, fix_branch)
        if head is not None and head != before:
            return FixWorkflowOutcome(pushed=True, head=head)
        outcome = "Claude finished without pushing a fix"
    else:
        outcome = f"the fix workflow ended {run.conclusion} before a fix was pushed"
    try:
        said = pipeline.claude_said(on, run.id)
    except RateLimited:
        raise
    except Exception:
        log.warning("%s: could not read what Claude concluded on run %s", on.repo, run.id,
                    exc_info=True)
        said = None
    entry = {"attempt": attempt, "outcome": outcome, "run_id": run.id, "html_url": run.html_url}
    if said:
        # Claude's own words: shown to the next attempt, and on the PR. Data
        # from a model, quoted, never acted on by the service.
        entry["claude_said"] = said
        entry["outcome"] = f"{outcome}. It said: {said}"
    return FixWorkflowOutcome(pushed=False, entry=entry)


@dataclass(frozen=True)
class FixJudgement:
    """Whether a CI run on the fix branch fixed the failure: shared by both engines.

    `kind` is one of `ignore` (not a run that counts), `closed`, `superseded`
    (the PR moved on), `fixed`, or `not_fixed`.
    """

    kind: str
    reason: str
    #: Every job that failed before passed and nothing else failed.
    ci_passed: bool = False
    guard: GuardResult | None = None
    trial_note: str | None = None


def judge_fix_run(
    pipeline: Pipeline, on: Target, run: WorkflowRun, *, workflow_id: int, judged: set[str],
    fix_branch: str, pr_number: int, head_sha: str, failed_jobs: list[str], cited: str,
    category: str, command: str | None, setup: str = "",
) -> FixJudgement:
    """Judge a completed CI run on a delegation's fix branch.

    Only the workflow that failed counts, only on the fix branch's latest
    commit, and only once per commit. A pass is checked by the diff guard and,
    with a sandbox, by trying the patch; either can turn it into a failure.
    """
    if run.workflow_id != workflow_id:
        return FixJudgement("ignore", "a different workflow; only the one that failed counts")
    if run.head_sha in judged:
        return FixJudgement("ignore", f"commit {run.head_sha[:8]} was already judged")
    head = pipeline.branch_head(on, fix_branch)
    if run.head_sha != head:
        return FixJudgement("ignore", f"commit {run.head_sha[:8]} is not the fix branch's latest")
    pull = pipeline.pull(on, pr_number)
    if pull.state != "open":
        return FixJudgement("closed", f"#{pr_number} was closed")
    if pull.head_sha not in (head_sha, head):
        return FixJudgement("superseded", f"#{pr_number} moved on to {pull.head_sha[:8]}; the "
                                          f"fix was for {head_sha[:8]}")

    jobs = pipeline.jobs(on, run.id)
    fixed, why = check_fixed(jobs, failed_jobs)
    if not fixed:
        return FixJudgement("not_fixed", why)
    files, truncated = pipeline.compare(on, head_sha, run.head_sha)
    result = guard(files, truncated=truncated, cited=cited, allow_pins=allows_pins(category))
    trial_note: str | None = None
    if result.ok and command:
        trial = pipeline.try_fix(on, head_sha, command, head_sha, run.head_sha, setup=setup)
        if trial is not None:
            trial_note = trial.verdict()
            if trial.before.ran and not trial.before.passed and not trial.fixed:
                result = GuardResult(
                    (*result.violations, f"sandbox: {trial_note}"), result.flags, result.files)
            elif not trial.fixed:
                result = GuardResult(
                    result.violations, (*result.flags, f"sandbox: {trial_note}"), result.files)
    if result.ok:
        return FixJudgement("fixed", why, ci_passed=True, guard=result, trial_note=trial_note)
    return FixJudgement("not_fixed", "CI passed, but the diff guard failed", ci_passed=True,
                        guard=result, trial_note=trial_note)
