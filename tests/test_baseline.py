"""Recording a baseline: the report, the verdicts and the entry come from one
sweep, and a sweep that is not whole is not recorded.

No model is called. The answers are written straight into a cache directory,
under the keys the agent looks them up by.
"""

from __future__ import annotations

import json
import shutil
from collections import Counter
from pathlib import Path

import pytest
from typer.testing import CliRunner

from ci_triage import agent, cli, version
from ci_triage.baseline import NotRecordable, corpus, record, report_path
from ci_triage.eval import run_eval
from ci_triage.gate import BASELINE, Baseline, judge, load_baseline

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "fixtures" / "sweep__30005725094"
MODEL = "openrouter:openai/gpt-oss-120b"
OTHER = {"model": "groq:other", "cited": 48, "verified": 44, "min_answered": 28, "source": "é"}


@pytest.fixture(autouse=True)
def _fresh_prompt_version():
    version.prompt_version.cache_clear()
    yield
    version.prompt_version.cache_clear()


@pytest.fixture
def repo(tmp_path: Path, monkeypatch) -> Path:
    """A checkout with two captured runs, a baseline for another model, and an
    empty verdict cache."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(agent, "CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(agent, "build_agent", _only_for_the_version(agent.build_agent))
    for name in ("run__1", "run__2"):
        shutil.copytree(FIXTURE, tmp_path / "fixtures" / name)
    BASELINE.parent.mkdir()
    BASELINE.write_text(json.dumps([OTHER]))
    return tmp_path


def _only_for_the_version(real):
    """`version.prompt_surface` builds an agent to read its schemas. Anything
    else building one is about to call a model."""
    from pydantic_ai.models.test import TestModel

    def build(model, **kw):
        assert isinstance(model, TestModel), f"called {model}"
        return real(model, **kw)

    return build


def _answer(fixture: str, *, quote: str | None = None, model: str = MODEL,
            confidence: float = 0.9) -> Path:
    """Put a verdict for `fixture` in the cache. Its one citation is a line of
    the log, unless `quote` says otherwise."""
    log = next(p for p in sorted((FIXTURE / "logs").rglob("*.txt")) if p.is_file())
    lines = log.read_text().splitlines()
    at = next(i for i, line in enumerate(lines, 1) if len(line) > 60)
    real = lines[at - 1].split(" ", 1)[1].strip()
    path = agent.verdict_file(Path("fixtures") / fixture, model=model)
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps({
        "verdict": {
            "category": "infra", "confidence": confidence, "summary": "s", "reasoning": "r",
            "evidence": [{"job_name": "j", "log_path": log.relative_to(FIXTURE / "logs").as_posix(),
                          "line_start": at, "line_end": at, "quote": quote or real, "why": "w"}],
        },
        "repair_policy": 2, "repairs": 0, "trail": [],
    }))
    return path


def _baseline(*args: str):
    return CliRunner().invoke(cli.app, ["baseline", "--model", MODEL, *args])


def _files() -> dict[str, bytes]:
    return {str(p): p.read_bytes() for d in ("regression", "reports")
            for p in sorted(Path(d).rglob("*")) if p.is_file()}


# -- what it writes --------------------------------------------------------


def test_it_writes_the_report_the_verdicts_and_the_entry_together(repo) -> None:
    used = {_answer("run__1"), _answer("run__2")}
    (repo / "cache" / "0123456789abcdef.json").write_text("{}")  # another sweep's answer
    result = _baseline("--json", "reports/r.json")
    assert result.exit_code == 0, result.output

    verdicts = Path("regression/verdicts")
    assert {p.name: p.read_bytes() for p in verdicts.iterdir()} == {
        p.name: p.read_bytes() for p in used}

    entry = load_baseline(model=MODEL)
    report = json.loads(Path("reports/r.json").read_text())
    assert (entry.cited, entry.verified, entry.min_answered) == (2, 2, 2)
    assert (report["citations"]["cited"], report["citations"]["verified"]) == (2, 2)
    assert entry.prompt_version == report["versions"]["prompt"] == version.prompt_version()
    assert entry.source.startswith("reports/r.json: ") and "2 of 2 fixtures" in entry.source
    assert judge(report, entry).passed


def test_the_verdicts_it_writes_are_enough_to_score_again(repo, monkeypatch) -> None:
    """What CI does: `CI_TRIAGE_CACHE=regression/verdicts`, and nothing else."""
    _answer("run__1"), _answer("run__2")
    assert _baseline().exit_code == 0
    shutil.rmtree(repo / "cache")
    monkeypatch.setattr(agent, "CACHE_DIR", Path("regression/verdicts"))
    paths, _ = corpus(Path("fixtures"))
    again = run_eval(paths, model=MODEL, cached_only=True)
    assert judge(again.to_dict(), load_baseline(model=MODEL)).passed


def test_other_models_keep_their_entries(repo) -> None:
    _answer("run__1"), _answer("run__2")
    for _ in range(2):  # added, then replaced
        assert _baseline().exit_code == 0
        entries = json.loads(BASELINE.read_text())
        assert entries[0] == OTHER
        assert [e["model"] for e in entries] == [OTHER["model"], MODEL]


def test_stale_verdicts_go_and_another_models_live_ones_stay(repo) -> None:
    verdicts = Path("regression/verdicts")
    verdicts.mkdir()
    (verdicts / "0123456789abcdef.json").write_text("{}")
    theirs = _answer("run__1", model=OTHER["model"])
    shutil.copy(theirs, verdicts)
    mine = {_answer("run__1").name, _answer("run__2").name}
    result = _baseline()
    assert result.exit_code == 0 and "removed 1 stale" in result.output
    assert {p.name for p in verdicts.iterdir()} == mine | {theirs.name}


def test_leaving_a_run_out_does_not_drop_another_models_verdict_for_it(repo) -> None:
    verdicts = Path("regression/verdicts")
    verdicts.mkdir()
    theirs = {_answer(run, model=OTHER["model"]) for run in ("run__1", "run__2")}
    for path in theirs:
        shutil.copy(path, verdicts)
    mine = _answer("run__1").name
    result = _baseline("--exclude", "run__2")
    assert result.exit_code == 0 and "removed 0 stale" in result.output
    assert {p.name for p in verdicts.iterdir()} == {p.name for p in theirs} | {mine}


def test_the_committed_verdicts_can_be_the_cache(repo, monkeypatch) -> None:
    """A change to the citation check is recorded from the committed verdicts:
    the model is asked nothing new, so there is no other cache to read."""
    monkeypatch.setattr(agent, "CACHE_DIR", Path("regression/verdicts"))
    before = {p.name: p.read_bytes() for p in (_answer("run__1"), _answer("run__2"))}
    assert _baseline().exit_code == 0
    assert {p.name: p.read_bytes() for p in Path("regression/verdicts").iterdir()} == before


def test_a_lower_baseline_is_recorded_and_said_out_loud(repo) -> None:
    _answer("run__1"), _answer("run__2")
    better = {"model": MODEL, "cited": 90, "verified": 90, "min_answered": 2}
    BASELINE.write_text(json.dumps([better]))
    _answer("run__2", quote="nobody ever logged this")
    result = _baseline()
    assert result.exit_code == 0
    assert "against the entry it replaces (90/90)" in result.output
    assert "1/2 = 50%" in result.output
    # A confident verdict on an invented quote: no baseline makes that pass.
    assert "the gate will fail on this sweep" in result.output


# -- what it refuses -------------------------------------------------------


def _refused(because: str, *args: str) -> None:
    before = _files()
    result = _baseline(*args)
    assert result.exit_code == 1 and because in result.output, result.output
    assert _files() == before, "a refusal writes nothing"


def test_an_incomplete_sweep_is_refused(repo) -> None:
    _answer("run__1")
    _refused("1 of 2 fixture(s) have no verdict")


def test_the_refusal_names_both_ways_out(repo) -> None:
    """The unanswered run may be one held out on purpose, and "finish the sweep"
    alone would send it to a paid model."""
    _answer("run__1")
    said = " ".join(_baseline().output.split())
    assert "run__2" in said and "--exclude <name>" in said


def test_eval_leaves_out_what_it_is_told_to(repo, monkeypatch) -> None:
    monkeypatch.setattr(cli, "FIXTURES", Path("fixtures"))
    _answer("run__1"), _answer("run__2")

    def scored(*args: str):
        return CliRunner().invoke(cli.app, ["eval", "--cached-only", "--model", MODEL, *args])

    left = scored("--exclude", "run__2*")
    assert left.exit_code == 0 and "scoring 1 fixture(s)" in left.output
    assert "run__2" not in left.output
    typo = scored("--exclude", "run_2")
    assert typo.exit_code == 1 and "matches none" in typo.output


def test_a_verdict_still_to_be_repaired_does_not_count_as_answered(repo) -> None:
    _answer("run__1")
    path = _answer("run__2", quote="nobody ever logged this")
    blob = json.loads(path.read_text())
    del blob["repair_policy"]
    path.write_text(json.dumps(blob))
    _refused("1 of 2 fixture(s) have no verdict")


def test_a_stopped_sweep_is_refused(repo, monkeypatch) -> None:
    _answer("run__1"), _answer("run__2")
    real = run_eval

    def stopped(*a, **kw):
        import dataclasses
        return dataclasses.replace(real(*a, **kw), stopped_early="429")

    monkeypatch.setattr("ci_triage.baseline.run_eval", stopped)
    _refused("stopped early: 429")


def test_a_checkout_without_the_whole_corpus_is_refused(repo) -> None:
    """A clone holds every `meta.json` and one run's logs. All one answered is
    not a sweep, and recording it would throw the other verdicts away."""
    _answer("run__1"), _answer("run__2")
    Path("fixtures/run__3").mkdir()
    Path("fixtures/run__3/meta.json").write_text("{}")
    _refused("1 run(s) of the corpus have no logs in this checkout (run__3)")


def test_a_run_left_out_is_named_in_the_entry(repo) -> None:
    _answer("run__1")
    result = _baseline("--exclude", "run__2*")
    assert result.exit_code == 0, result.output
    entry = load_baseline(model=MODEL)
    assert entry.min_answered == 1 and entry.source.endswith("left out: run__2")


def test_an_exclusion_that_matches_nothing_is_refused(repo) -> None:
    _answer("run__1"), _answer("run__2")
    _refused("matches no captured run", "--exclude", "run_2")


def test_an_empty_corpus_is_refused(repo) -> None:
    with pytest.raises(NotRecordable):
        record([], model=MODEL)


def test_the_report_is_named_as_the_others_are() -> None:
    assert (ROOT / report_path(MODEL, "2026-12-14")).exists()


# -- the property the gate rests on ----------------------------------------


def test_a_changed_prompt_answers_nothing_and_fails_the_gate(repo, monkeypatch) -> None:
    """The verdicts in the repository answer for the agent they were given by.
    Add a word to the prompt and none is found, so the gate cannot pass on the
    old agent's answers: the author has to sweep again."""
    _answer("run__1"), _answer("run__2")
    paths, _ = corpus(Path("fixtures"))
    base = Baseline(model=MODEL, cited=2, verified=2, min_answered=2)
    before = run_eval(paths, model=MODEL, cached_only=True).to_dict()
    assert before["answered"] == 2 and judge(before, base).passed

    version.prompt_version.cache_clear()
    monkeypatch.setattr(agent, "INSTRUCTIONS", agent.INSTRUCTIONS + " Please.")
    after = run_eval(paths, model=MODEL, cached_only=True).to_dict()
    result = judge(after, base)
    assert not result.passed
    assert "only 0 fixtures answered; the gate needs 2" in result.reasons
    _refused("2 of 2 fixture(s) have no verdict")


# -- what is committed -----------------------------------------------------


def test_the_committed_verdicts_are_the_ones_the_baseline_was_measured_on() -> None:
    """Needs no corpus, so CI checks it on every change, gate or no gate."""
    entry = load_baseline(ROOT / BASELINE, model=MODEL)
    report = json.loads((ROOT / entry.source.split(": ")[0]).read_text())
    assert (entry.cited, entry.verified, entry.min_answered, entry.prompt_version) == (
        report["citations"]["cited"], report["citations"]["verified"], report["answered"],
        report["versions"]["prompt"])

    def same(verdicts) -> Counter[str]:
        return Counter(json.dumps(v, sort_keys=True) for v in verdicts)

    # Contained, not equal: the directory may hold other models' verdicts too.
    committed = [json.loads(p.read_text())["verdict"]
                 for p in (ROOT / "regression" / "verdicts").glob("*.json")]
    assert same(s["verdict"] for s in report["scores"]) <= same(committed)
    cited = {e["source"].split(": ")[0] for e in json.loads((ROOT / BASELINE).read_text())}
    recorded = same(s["verdict"] for r in cited
                    for s in json.loads((ROOT / r).read_text())["scores"] if s.get("verdict"))
    assert same(committed) <= recorded, "a verdict no baseline entry was measured on"
