import { describe, expect, it } from "vitest";

import { byOrigin, fixState, headline, needsYou, prNumber, repoHealth, timeAgo, when } from "@/lib/failures";
import { delegation, run, summary, verdict } from "@/lib/testing";

const NOW = Date.parse("2026-12-10T12:00:00Z");

describe("headline and prNumber", () => {
  it("prefers the pull request's title, then the commit's first line, then the run number", () => {
    expect(headline(run({ run: summary() }))).toBe("Round discounts down");
    expect(headline(run({ run: summary({ title: null, commit_message: "Fix the cart\n\nmore" }) }))).toBe("Fix the cart");
    expect(headline(run({ run_id: 42 }))).toBe("run #42");
  });

  it("reads the first pull request, or none", () => {
    expect(prNumber(run({ run: summary({ pull_requests: [4, 9] }) }))).toBe(4);
    expect(prNumber(run({ run: summary({ pull_requests: [] }) }))).toBeNull();
    expect(prNumber(run())).toBeNull();
  });
});

describe("fixState", () => {
  it("is investigating while a run moves and has no verdict", () => {
    expect(fixState(run({ status: "queued" }), undefined)).toEqual({
      tone: "active",
      label: "Investigating",
      detail: "waiting for a worker",
    });
  });

  it("says the triage stopped when it failed, even with a delegation", () => {
    expect(fixState(run({ status: "failed" }), delegation()).label).toBe("The triage stopped");
  });

  it("reads the delegation before the verdict", () => {
    const r = run({ status: "posted", verdict: verdict({ suggested_fix: "round down" }) });
    expect(fixState(r, delegation({ status: "fixed", fix_pr: 9 }))).toEqual({
      tone: "ok",
      label: "Fixed by Claude",
      detail: "fix PR #9 · its CI is green",
    });
    expect(fixState(r, delegation({ status: "fixed" })).detail).toBe("ci-triage/fix-100 · its CI is green");
    expect(fixState(r, delegation({ status: "retry", attempt: 0 })).detail).toBe("attempt 1 of 2");
    expect(fixState(r, delegation({ status: "proposed" })).tone).toBe("warn");
    expect(fixState(r, delegation({ status: "gave_up", closed_reason: null, error: "boom" })).detail).toBe("boom");
    expect(fixState(r, delegation({ status: "stale", closed_reason: "no CI run" }))).toEqual({
      tone: "muted",
      label: "Fix stale",
      detail: "no CI run",
    });
  });

  it("waits for the reviewer, and says so when a quote failed", () => {
    const held = run({ status: "awaiting_review", verdict: verdict({ suggested_fix: "round down" }), evidence_ok: true });
    expect(fixState(held, undefined)).toEqual({
      tone: "warn",
      label: "Fix suggested · waiting for you",
      detail: "round down",
    });
    expect(fixState({ ...held, evidence_ok: false }, undefined).detail).toBe("a quoted line is not in the log");
    const plain = run({ status: "awaiting_review", verdict: verdict(), reason: "confidence 0.55 below 0.70" });
    expect(fixState(plain, undefined)).toEqual({
      tone: "warn",
      label: "Waiting for you",
      detail: "confidence 0.55 below 0.70",
    });
  });

  it("shows the reviewer's edited fix in place of the agent's", () => {
    const r = run({
      status: "posted",
      verdict: verdict({ suggested_fix: "the agent's" }),
      review_edit: { suggested_fix: "the reviewer's" },
    });
    expect(fixState(r, undefined)).toEqual({ tone: "ok", label: "Fix suggested", detail: "the reviewer's" });
  });

  it("hints at a re-run only for failures a re-run can clear", () => {
    const of = (category: "flaky" | "infra" | "regression") =>
      fixState(run({ status: "posted", verdict: verdict({ category }) }), undefined);
    expect(of("flaky")).toEqual({ tone: "muted", label: "No code change needed", detail: "re-running should clear it" });
    expect(of("infra").detail).toBe("re-running should clear it");
    expect(of("regression").detail).toBeNull();
  });

  it("falls back to the status in words", () => {
    expect(fixState(run({ status: "no_pr", reason: "no open pull request" }), undefined)).toEqual({
      tone: "muted",
      label: "no pr",
      detail: "no open pull request",
    });
  });
});

describe("needsYou", () => {
  it("is a verdict waiting for review or a fix waiting to be sent", () => {
    expect(needsYou(run({ status: "awaiting_review" }), undefined)).toBe(true);
    expect(needsYou(run({ status: "posted" }), delegation({ status: "proposed" }))).toBe(true);
    expect(needsYou(run({ status: "posted" }), delegation({ status: "dispatched" }))).toBe(false);
  });

  it("is over once Claude's fix has landed", () => {
    expect(needsYou(run({ status: "awaiting_review" }), delegation({ status: "fixed" }))).toBe(false);
  });
});

describe("byOrigin", () => {
  it("keeps the open delegation over an older closed one on the same run", () => {
    const closed = delegation({ id: 1, status: "gave_up" });
    const open = delegation({ id: 2, status: "dispatched" });
    expect(byOrigin([closed, open]).get(100)?.id).toBe(2);
    expect(byOrigin([open, closed]).get(100)?.id).toBe(2);
  });

  it("keeps the first when neither or both are open", () => {
    const a = delegation({ id: 1, status: "gave_up" });
    const b = delegation({ id: 2, status: "stale" });
    expect(byOrigin([a, b]).get(100)?.id).toBe(1);
    expect(byOrigin([delegation({ id: 3, origin_run: 5 })]).get(5)?.id).toBe(3);
  });
});

describe("repoHealth", () => {
  it("lists connected repos first, then any other seen in runs, with their counts", () => {
    const fresh = run({ id: 1, run_id: 100, repo: "octo/app", status: "awaiting_review", run: summary() });
    const old = run({ id: 2, run_id: 101, repo: "octo/app", run: summary({ created_at: "2026-12-08T10:00:00Z" }) });
    const other = run({ id: 3, run_id: 200, repo: "octo/other", received_at: "2026-12-10T11:00:00Z" });
    const health = repoHealth(
      [
        { repo: "octo/quiet", hook_id: 1, connected_at: "2026-12-01T00:00:00Z" },
        { repo: "octo/app", hook_id: 2, connected_at: "2026-12-01T00:00:00Z" },
      ],
      [fresh, old, other],
      new Map([[101, delegation({ origin_run: 101, status: "fixed" })]]),
      NOW,
    );
    expect(health.map((h) => h.repo)).toEqual(["octo/quiet", "octo/app", "octo/other"]);
    expect(health[0]).toMatchObject({ connected: true, failedToday: 0, needsYou: 0, fixed: 0, last: null });
    expect(health[1]).toMatchObject({ connected: true, failedToday: 1, needsYou: 1, fixed: 1 });
    expect(health[1].last?.id).toBe(1);
    expect(health[2]).toMatchObject({ connected: false, failedToday: 1 });
  });
});

describe("when and timeAgo", () => {
  it("uses GitHub's time for the run, else when the service heard of it", () => {
    expect(when(run({ run: summary() }))).toBe(Date.parse("2026-12-10T10:00:00Z"));
    expect(when(run({ run: summary({ created_at: null }) }))).toBe(Date.parse("2026-12-10T10:01:00Z"));
    expect(when(run())).toBe(Date.parse("2026-12-10T10:01:00Z"));
  });

  it("reads as a person would say it", () => {
    const ago = (seconds: number) => timeAgo(NOW - seconds * 1000, NOW);
    expect(ago(-30)).toBe("just now");
    expect(ago(59)).toBe("just now");
    expect(ago(5 * 60)).toBe("5 min ago");
    expect(ago(3 * 3600)).toBe("3 h ago");
    expect(ago(24 * 3600)).toBe("yesterday");
    expect(ago(4 * 24 * 3600)).toBe("4 days ago");
  });
});
