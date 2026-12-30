"""Record a finished sweep as the baseline the gate judges against.

The regression gate reads three things from the repository: the entry in
`regression/baseline.json`, the report that entry cites, and the verdicts under
`regression/verdicts/` that CI scores again. Kept up by hand, they drift: an
entry from one sweep, verdicts from another, and a gate that fails, or passes,
for a reason nobody can find. `ci-triage baseline` writes all three from one
scoring of the verdict cache.

It never calls a model. The sweep is paid for first, with `ci-triage eval`, and
this reads what that left in the cache.

**What it refuses.** A corpus that is not all answered, and a checkout that does
not hold the whole corpus: a clone has 43 `meta.json` files and one run's logs,
and "1 of 1 answered" is not a sweep. Nothing is written in either case. A
captured run can be left out on purpose, by name, and the entry then says so.

**What it does not judge.** Whether the new numbers are good. A pull request
that records a lower baseline is judged by CI against that lower baseline, so
the command compares the sweep with the entry it replaces and prints the
result. The change to `baseline.json` is what a reviewer has to look at.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path

from ci_triage.agent import verdict_file
from ci_triage.eval import FIXTURES, find_fixtures, run_eval, write_report
from ci_triage.gate import BASELINE, Baseline, GateResult, judge

#: The verdicts the baseline was measured on, in the files the cache writes.
#: CI points `CI_TRIAGE_CACHE` here.
VERDICTS = Path("regression/verdicts")

REPORTS = Path("reports")


class NotRecordable(Exception):
    """The sweep in the cache cannot stand as a baseline. Nothing was written."""


@dataclass(frozen=True)
class Recorded:
    entry: Baseline
    #: The entry this one took the place of, and the new sweep judged against it.
    replaced: Baseline | None
    against_replaced: GateResult | None
    #: The new sweep judged against its own entry. It fails when a confident
    #: verdict rests on an invented quote, which no baseline excuses.
    against_itself: GateResult
    report: Path
    verdicts: int
    removed: list[str]


def corpus(root: Path = FIXTURES, *, exclude: Sequence[str] = ()) -> tuple[list[Path], list[str]]:
    """The captured runs to record, and the names of those left out.

    `exclude` takes names or patterns (`erigon__*`). One that matches nothing is
    refused, since it is a typo, and what it meant to leave out is still in.
    Every run has its `meta.json` in git and only some have their logs on this
    disk; the ones that do not have to be left out by name, not by accident.
    """
    names = sorted({f.parent.name for kind in ("run.json", "meta.json") for f in root.glob(f"*/{kind}")})
    left_out: set[str] = set()
    for pattern in exclude:
        matched = {n for n in names if fnmatchcase(n, pattern)}
        if not matched:
            raise NotRecordable(f"--exclude {pattern} matches no captured run")
        left_out |= matched
    paths = [p for p in find_fixtures(root) if p.name not in left_out]
    if absent := sorted(set(names) - left_out - {p.name for p in paths}):
        raise NotRecordable(
            f"{len(absent)} run(s) of the corpus have no logs in this checkout "
            f"({_some(absent)}): a baseline is measured on all of it")
    return paths, sorted(left_out)


def report_path(model: str, day: str) -> Path:
    """`reports/eval-openrouter-gpt-oss-120b-2026-12-14.json`, as the others are named."""
    provider, _, name = model.rpartition(":")
    slug = "-".join(part for part in (provider, name.rsplit("/", 1)[-1]) if part)
    return REPORTS / f"eval-{slug}-{day}.json"


def record(
    fixtures: Sequence[Path],
    *,
    model: str,
    left_out: Sequence[str] = (),
    report: Path | None = None,
    baseline: Path = BASELINE,
    verdicts: Path = VERDICTS,
) -> Recorded:
    """Score `fixtures` from the verdict cache and write report, verdicts and entry.

    Everything is read and checked before the first write, so a refusal leaves
    the committed baseline as it was. Reading first also lets the cache *be*
    `regression/verdicts`: a change to the citation check asks the model nothing
    new, and is recorded from the committed verdicts.
    """
    if not fixtures:
        raise NotRecordable("no captured runs to score")
    swept = run_eval(fixtures, model=model, cached_only=True)
    if swept.errored:
        raise NotRecordable(
            f"{len(swept.errored)} of {len(fixtures)} fixture(s) have no verdict from {model} "
            f"for the agent as it is now ({_some([s.fixture for s in swept.errored])}). "
            f"Either sweep them: ci-triage eval --model {model} <names>; "
            "or, for runs held out on purpose, leave them out here: --exclude <name>")
    if swept.stopped_early or len(swept.scores) != len(fixtures):
        raise NotRecordable(f"the sweep stopped early: {swept.stopped_early}")
    if not swept.cited:
        raise NotRecordable("no citations to score")

    used = {f.name: f.read_bytes() for f in (verdict_file(p, model=model) for p in fixtures)}
    entries: list[dict] = json.loads(baseline.read_text()) if baseline.exists() else []
    # Other models are looked up on the runs left out here too: they are left out
    # of this sweep, not of theirs.
    root = fixtures[0].parent
    captured = [*fixtures, *(p for p in find_fixtures(root) if p.name in left_out)]
    stale = _stale(verdicts, used, captured, [e["model"] for e in entries if e["model"] != model])

    day = f"{swept.started_at:%Y-%m-%d}"
    report = report or report_path(model, day)
    answered = len(swept.answered)
    source = (f"{_shown(report)}: verdicts re-scored from the cache on {day}, "
              f"{answered} of {len(fixtures)} fixtures answered")
    if left_out:
        source += f"; left out: {', '.join(left_out)}"
    entry = Baseline(
        model=model, cited=swept.cited, verified=swept.verified, min_answered=answered,
        source=source, prompt_version=swept.versions.get("prompt"))

    replaced = next((Baseline.model_validate(e) for e in entries if e["model"] == model), None)
    dumped = entry.model_dump()
    if replaced:
        entries = [dumped if e["model"] == model else e for e in entries]
    else:
        entries.append(dumped)

    verdicts.mkdir(parents=True, exist_ok=True)
    for name, blob in used.items():
        (verdicts / name).write_bytes(blob)
    for path in stale:
        path.unlink()
    write_report(swept, report)
    baseline.parent.mkdir(parents=True, exist_ok=True)
    baseline.write_text(json.dumps(entries, indent=2, ensure_ascii=False) + "\n")

    scored = swept.to_dict()
    return Recorded(
        entry=entry, replaced=replaced,
        against_replaced=judge(scored, replaced) if replaced else None,
        against_itself=judge(scored, entry),
        report=report, verdicts=len(used), removed=[p.name for p in stale])


def _stale(
    verdicts: Path, used: dict[str, bytes], fixtures: Sequence[Path], other_models: Sequence[str]
) -> list[Path]:
    """Files under `verdicts` that nothing can read any more.

    A file is named by a hash and does not say whose it is. So a leftover is
    looked for under the keys the other models in the baseline have now, and
    kept if one of them would still read it: recording one model must not
    empty another's sweep. After a prompt change none would, and all go.
    """
    leftover = {p.name: p for p in sorted(verdicts.glob("*.json")) if p.name not in used}
    for model in other_models:
        if not leftover:
            break
        for fixture in fixtures:
            leftover.pop(verdict_file(fixture, model=model).name, None)
    return list(leftover.values())


def _shown(path: Path) -> str:
    """Relative to the repository when it is inside it: the entry is committed,
    and an absolute path names somebody's home directory."""
    full = path.resolve()
    here = Path.cwd().resolve()
    return full.relative_to(here).as_posix() if full.is_relative_to(here) else path.name


def _some(names: Sequence[str], n: int = 5) -> str:
    shown = ", ".join(names[:n])
    return f"{shown} and {len(names) - n} more" if len(names) > n else shown
