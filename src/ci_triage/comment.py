"""What a verdict or a delegation says on a pull request, and whether it may.

Used by the Temporal workflows, the frozen SQLite engine (`service.py`, ADR
0016) and the GitHub Action, so a verdict reads the same and is held to the
same posting rule whichever of them posts it. Everything here is pure, which
Temporal needs: a workflow calls these functions again on every replay, and
they must answer the same each time.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from ci_triage.models import FixPlan, Route, Verdict, VerdictEdit, WorkflowRun
from ci_triage.prose import code, fenced, inert, inert_line
from ci_triage.store import Status

if TYPE_CHECKING:
    from ci_triage.agent import TriageResult


def comment_marker(run_id: int) -> str:
    """Hidden tag identifying the comment about one run, across its attempts."""
    return f"<!-- ci-triage run:{run_id} -->"


#: Who "approved" a diagnosis posted alongside an automatic delegation. Not a
#: valid GitHub login, so no person can be mistaken for it.
AUTO_REVIEWER = "ci-triage[auto]"


def render_comment(
    run: WorkflowRun,
    v: Verdict,
    *,
    approved_by: str | None = None,
    trail: list[str] | tuple[str, ...] = (),
    edit: VerdictEdit | None = None,
) -> str:
    """The PR comment for one verdict.

    Every quote is shown with its coordinates, and the footer says why the
    comment exists at all — because each of those quotes was found at the place
    it claims to be. A reader who doubts the verdict can check it in one click.

    Only called for a verdict whose citations all verified, so the evidence
    shown is the verdict's own. A suggested fix only reaches a comment through
    a reviewer, and the footer names them. So does it when the reviewer changed
    the words (`edit`): what a person wrote is never passed off as the agent's.

    The model wrote its prose after reading a log a stranger may have written,
    so nothing in it may notify, link or forge a marker (`prose.py`). That
    holds for a field a reviewer edited too. An edit starts from the model's
    words, and a reviewer who fixes a typo has not vouched for a mention that
    was already in the sentence.
    """
    edited = edit.changes(v) if edit is not None else []
    if edit is not None:
        v = edit.apply(v)
    lines = [
        comment_marker(run.id),
        f"### CI triage: **{v.category.value}** (confidence {v.confidence:.2f})",
        "",
        inert_line(v.summary),
        "",
        f"<details><summary>Evidence — {len(v.evidence)} citation(s), "
        "each verified against the log</summary>",
        "",
    ]
    for ev in v.evidence:
        span = f"line {ev.line_start}" if ev.line_start == ev.line_end else (
            f"lines {ev.line_start}-{ev.line_end}"
        )
        lines += [
            f"**{inert_line(ev.job_name)}** · {code(ev.log_path)} {span}",
            f"> {inert_line(ev.why)}",
            "",
            fenced(ev.quote, "text"),
            "",
        ]
    lines += ["</details>", ""]
    if trail:
        lines += ["<details><summary>How it was diagnosed</summary>", ""]
        lines += [f"{i}. {inert_line(t)}" for i, t in enumerate(trail, 1)]
        lines += ["", "</details>", ""]
    if v.reasoning.strip():
        lines += ["<details><summary>Reasoning</summary>", "", inert(v.reasoning), "",
                  "</details>", ""]
    if v.suggested_fix:
        lines += ["**Suggested fix**", "", inert(v.suggested_fix), ""]
    if approved_by == AUTO_REVIEWER:
        why = "with its fix handed to Claude automatically (`CI_TRIAGE_DELEGATE=auto`)"
    elif approved_by and edited:
        why = f"after review by @{approved_by}, who edited its {' and '.join(edited)}"
    elif approved_by:
        why = f"after review by @{approved_by}"
    else:
        why = "because its confidence cleared the threshold"
    lines.append(
        f"<sub>[run {run.id}, attempt {run.run_attempt}]({run.html_url}) · posted by ci-triage "
        f"{why}, and every quoted line was found where it says it is.</sub>"
    )
    return "\n".join(lines)


def decide(result: TriageResult, *, pulls: list[int], post_comments: bool) -> tuple[Status, str]:
    """Where a verdict goes. Pure, so the policy is testable without GitHub."""
    if not result.evidence_ok:
        bad = [c for c in result.checks if not c.ok]
        return Status.AWAITING_REVIEW, (
            f"{len(bad)} of {len(result.checks)} citation(s) failed verification: {bad[0].reason}"
        )
    if result.route is not Route.AUTO_POST:
        return Status.AWAITING_REVIEW, result.route_reason
    if not pulls:
        return Status.NO_PR, "no open pull request for this commit"
    if not post_comments:
        return Status.DRY_RUN, "CI_TRIAGE_POST_COMMENTS is off"
    return Status.POSTED, result.route_reason


def delegation_marker(delegation: int) -> str:
    return f"<!-- ci-triage delegation:{delegation} -->"


def render_fix_pr(pr_number: int, failed_jobs: list[str], head_branch: str, marker: str) -> str:
    """The body of the draft PR that carries Claude's fix: shared by both engines."""
    jobs = ", ".join(inert_line(j) for j in failed_jobs) or "none recorded"
    return (
        f"Claude's fix for the failing CI on #{pr_number}, from ci-triage's diagnosis.\n\n"
        "ci-triage follows this PR's CI and reports it fixed only when the jobs that "
        f"failed ({jobs}) pass, nothing else fails, and the diff guard passes. Merge it into "
        f"{code(head_branch)} if you accept it.\n\n{marker}"
    )


def render_note(
    marker: str, headline: str, detail: str = "", *, plan: FixPlan | None, fix_branch: str,
    fix_pr: int | None, attempt: int, max_attempts: int,
) -> str:
    """A delegation's PR comment, from its parts: shared by both engines."""
    lines = [marker, f"### ci-triage fix: {headline}", ""]
    if detail:
        lines += [detail, ""]
    if plan is not None and plan.feasible:
        from ci_triage.planner import render_plan

        lines += [
            "<details><summary>The plan Claude was given, checked against the code</summary>",
            "", inert(render_plan(plan)), "", "</details>", "",
        ]
    branch = f"`{fix_branch}`"
    where = f"draft PR #{fix_pr}" if fix_pr else f"branch {branch}"
    lines.append(
        f"<sub>Attempt {max(attempt, 1)} of {max_attempts} · {where} · ci-triage reports a "
        "fix only when the failing jobs pass on the fix branch's latest commit, nothing else "
        "fails, and the diff deletes, skips and reconfigures no test.</sub>"
    )
    return "\n".join(lines)
