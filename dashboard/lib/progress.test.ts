import { describe, expect, it } from "vitest";

import { isMoving, runTrack } from "@/lib/progress";
import { run, verdict } from "@/lib/testing";

describe("isMoving", () => {
  it("is true while a run will move on without a person", () => {
    expect(["queued", "running", "approved"].map((status) => isMoving(run({ status: status as never })))).toEqual([
      true,
      true,
      true,
    ]);
  });

  it("is false once it has landed or waits for someone", () => {
    for (const status of ["posted", "awaiting_review", "rejected", "failed", "no_pr", "dry_run"] as const) {
      expect(isMoving(run({ status }))).toBe(false);
    }
  });
});

describe("runTrack", () => {
  it("puts a queued run at the first station, waiting", () => {
    const t = runTrack(run({ status: "queued" }));
    expect(t.states).toEqual(["active", "idle", "idle", "idle", "idle"]);
    expect(t.notes[0]).toBe("waiting for a worker");
    expect(t.terminus).toBeNull();
  });

  it("calls a running run investigating when the engine reports no step", () => {
    const t = runTrack(run({ status: "running" }));
    expect(t.states).toEqual(["done", "active", "idle", "idle", "idle"]);
    expect(t.notes[1]).toBe("investigating");
  });

  it("follows the workflow's step, and shows the verdict as soon as there is one", () => {
    const t = runTrack(run({ status: "running", step: "verify", verdict: verdict() }));
    expect(t.states).toEqual(["done", "done", "done", "active", "idle"]);
    expect(t.notes[2]).toBe("regression · 96%");
    expect(t.notes[3]).toBe("checking each quote");
    expect(t.category).toBe("regression");
  });

  it("marks the station a failed run stopped at", () => {
    const t = runTrack(run({ status: "failed", step: "capture" }));
    expect(t.states).toEqual(["failed", "idle", "idle", "idle", "idle"]);
    expect(t.notes[0]).toBe("stopped");
    expect(t.terminus).toBeNull();
  });

  it("shows an approved run on its way to the pull request", () => {
    const t = runTrack(run({ status: "approved", verdict: verdict(), evidence_ok: true }));
    expect(t.states).toEqual(["done", "done", "done", "done", "active"]);
    expect(t.notes[4]).toBe("posting the comment");
  });

  it("ends a posted run at the posted terminus with every quote found", () => {
    const t = runTrack(run({ status: "posted", verdict: verdict(), evidence_ok: true }));
    expect(t.states).toEqual(["done", "done", "done", "done", "done"]);
    expect(t.notes[3]).toBe("every quote found");
    expect(t.terminus).toBe("posted");
  });

  it("blocks a run whose quote was not found, whatever its status", () => {
    const t = runTrack(run({ status: "awaiting_review", verdict: verdict(), evidence_ok: false }));
    expect(t.states.slice(3)).toEqual(["failed", "failed"]);
    expect(t.notes[3]).toBe("a quote not found");
    expect(t.terminus).toBe("blocked");
  });

  it("holds a sound verdict that waits for review", () => {
    const t = runTrack(run({ status: "awaiting_review", verdict: verdict(), evidence_ok: true }));
    expect(t.terminus).toBe("held");
    expect(t.states[4]).toBe("done");
  });

  it("names who rejected it", () => {
    const by = runTrack(run({ status: "rejected", evidence_ok: true, reviewed_by: "octocat" }));
    expect(by.notes[4]).toBe("rejected by @octocat");
    expect(by.terminus).toBe("held");
    expect(runTrack(run({ status: "rejected", evidence_ok: true })).notes[4]).toBe("rejected");
  });

  it("says why a postable verdict was not posted", () => {
    expect(runTrack(run({ status: "no_pr", evidence_ok: true })).notes[4]).toBe("no open pull request");
    expect(runTrack(run({ status: "dry_run", evidence_ok: true })).notes[4]).toBe("posting is off");
    expect(runTrack(run({ status: "no_pr", evidence_ok: true })).terminus).toBeNull();
  });
});
