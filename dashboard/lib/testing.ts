import type { Delegation, RunRecord, RunSummary, Verdict } from "@/lib/types";

/** Records as the service returns them, for tests: every field, overridable. */

export function verdict(over: Partial<Verdict> = {}): Verdict {
  return {
    category: "regression",
    confidence: 0.96,
    summary: "A test fails.",
    reasoning: "r",
    evidence: [],
    suggested_fix: null,
    ...over,
  };
}

export function summary(over: Partial<RunSummary> = {}): RunSummary {
  return {
    title: "Round discounts down",
    workflow: "CI",
    branch: "round-down",
    sha: "0073f95",
    event: "pull_request",
    actor: "octocat",
    created_at: "2026-12-10T10:00:00Z",
    commit_message: "Round discounts down\n\nSecond line.",
    pull_requests: [4],
    failed_jobs: ["test"],
    ...over,
  };
}

export function run(over: Partial<RunRecord> = {}): RunRecord {
  return {
    id: 1,
    repo: "octo/app",
    run_id: 100,
    run_attempt: 1,
    html_url: "https://github.com/octo/app/actions/runs/100",
    status: "posted",
    attempts: 1,
    received_at: "2026-12-10T10:01:00Z",
    updated_at: "2026-12-10T10:02:00Z",
    fixture: null,
    verdict: null,
    route: null,
    reason: null,
    evidence_ok: null,
    comment: null,
    comment_url: null,
    error: null,
    reviewed_by: null,
    reviewed_at: null,
    review_note: null,
    ...over,
  };
}

export function delegation(over: Partial<Delegation> = {}): Delegation {
  return {
    id: 7,
    repo: "octo/app",
    pr_number: 4,
    origin_run: 100,
    workflow_id: 1,
    failed_jobs: ["test"],
    head_branch: "round-down",
    head_sha: "0073f95",
    base_branch: "main",
    fix_branch: "ci-triage/fix-100",
    fix_pr: null,
    command: null,
    status: "dispatched",
    attempt: 1,
    max_attempts: 2,
    brief: "",
    history: [],
    last_run_id: null,
    guard_result: null,
    closed_reason: null,
    error: null,
    reviewed_by: null,
    comment_url: null,
    created_at: "2026-12-10T10:03:00Z",
    updated_at: "2026-12-10T10:03:00Z",
    deadline: null,
    ...over,
  };
}
