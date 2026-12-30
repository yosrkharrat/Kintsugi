"""A captured run gets one first score, and only a run nobody tuned on gets one.

A scripted model stands in for a real one. The runs are copies of the one
capture in git under a new run id, so each is a run the corpus does not hold.
What is pinned: who is refused, that a refusal never reaches the model, that a
line already written is never touched, and which failures count as a score.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from pydantic_ai.exceptions import (
    ContentFilterError,
    ModelAPIError,
    ModelHTTPError,
    UnexpectedModelBehavior,
)
from pydantic_ai.messages import ModelResponse, TextPart, ThinkingPart, ToolCallPart
from pydantic_ai.models.function import FunctionModel
from typer.testing import CliRunner

import ci_triage.agent as agent_mod
import ci_triage.version as version_mod
from ci_triage import cli
from ci_triage.first_contact import (
    TUNED,
    Contact,
    Refused,
    check_first_contact,
    load_contacts,
    render,
    score_first_contact,
)
from ci_triage.gate import wilson
from ci_triage.models import Evidence, FailureCategory, Verdict
from ci_triage.tools import TriageContext

CAPTURE = Path("fixtures/sweep__30005725094")
LAST_SWEEP = Path("reports/eval-openrouter-gpt-oss-120b-2026-12-14.json")
MODEL = "test:model"


def _answer(*, off: bool = False) -> dict:
    """A verdict whose one citation holds, or is a line off."""
    ctx = TriageContext(CAPTURE)
    group = ctx.groups[0]
    span = group.excerpt.spans[0]
    i = next(i for i, line in enumerate(span.lines) if line.strip())
    n = span.line_start + i + off
    ev = Evidence(
        job_name=group.representative.name, log_path=group.excerpt.log_path,
        line_start=n, line_end=n, quote=span.lines[i].strip(), why="because",
    )
    return Verdict(
        category=FailureCategory.INFRA, confidence=0.9, summary="s", reasoning="r", evidence=[ev]
    ).model_dump(mode="json")


class Bench:
    """A tmp corpus, a tmp ledger and a model that plays `script` in turn."""

    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.ledger = tmp / "reports" / "first-contact.jsonl"
        self.tuned = tmp / "regression" / "tuned-corpus.txt"
        self.tuned.parent.mkdir()
        self.tuned.write_text("# tuned on\nsweep__30005725094\n")
        self.script: list = [_answer()]
        self.calls = 0

    def capture(self, run_id: int = 990001, name: str | None = None) -> Path:
        dest = self.tmp / "fixtures" / (name or f"sweep__{run_id}")
        shutil.copytree(CAPTURE, dest)
        run = json.loads((dest / "run.json").read_text())
        run["id"] = run_id
        (dest / "run.json").write_text(json.dumps(run))
        return dest

    def play(self, messages, info) -> ModelResponse:
        step = self.script[min(self.calls, len(self.script) - 1)]
        self.calls += 1
        if isinstance(step, Exception):
            raise step
        if isinstance(step, ModelResponse):
            return step
        if isinstance(step, str):
            return ModelResponse(parts=[TextPart(step)])
        if "tool" in step:
            return ModelResponse(parts=[ToolCallPart(step["tool"], {})])
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, step)])

    def score(self, path: Path, model: str = MODEL) -> Contact:
        return score_first_contact(path, model=model, ledger=self.ledger, tuned=self.tuned)

    def check(self, path: Path, model: str = MODEL) -> str:
        return check_first_contact(path, model=model, ledger=self.ledger, tuned=self.tuned)


@pytest.fixture
def bench(tmp_path, monkeypatch) -> Bench:
    b = Bench(tmp_path)
    monkeypatch.setattr(agent_mod, "CACHE_DIR", tmp_path / "cache")
    real = agent_mod.build_agent
    # `prompt_version` builds an agent too, from a model that is not a name.
    monkeypatch.setattr(
        agent_mod, "build_agent",
        lambda model=MODEL, **kw: real(FunctionModel(b.play) if isinstance(model, str) else model, **kw),
    )
    return b


# -- a score ---------------------------------------------------------------


def test_the_first_score_is_one_line_naming_the_agent(bench):
    bench.score(bench.capture())
    [line] = bench.ledger.read_text().splitlines()
    entry = json.loads(line)
    assert entry.pop("date")
    assert entry == {
        "fixture": "sweep__990001",
        "model": MODEL,
        "prompt": version_mod.prompt_version(),
        "code": version_mod.code_version(),
        "first_try": [1, 1],
        "repaired": [1, 1],
        "every_citation_held": True,
        "error": None,
    }


def test_the_first_answer_is_kept_apart_from_the_repaired_one(bench):
    bench.script = [_answer(off=True), _answer()]
    c = bench.score(bench.capture())
    assert (c.first_try, c.repaired, c.every_citation_held) == ((0, 1), (1, 1), True)


def test_a_citation_that_never_holds_is_recorded_as_such(bench):
    bench.script = [_answer(off=True)]
    c = bench.score(bench.capture())
    assert (c.first_try, c.repaired, c.every_citation_held) == ((0, 1), (0, 1), False)


def test_a_second_run_leaves_the_first_line_as_it_was(bench):
    bench.score(bench.capture(990001))
    before = bench.ledger.read_text()
    bench.score(bench.capture(990002))
    assert bench.ledger.read_text().startswith(before)
    assert [c.fixture for c in load_contacts(bench.ledger)] == ["sweep__990001", "sweep__990002"]


def test_a_lost_final_newline_does_not_join_two_entries(bench):
    bench.score(bench.capture(990001))
    bench.ledger.write_text(bench.ledger.read_text().rstrip("\n"))
    bench.score(bench.capture(990002))
    assert len(load_contacts(bench.ledger)) == 2


# -- who is refused --------------------------------------------------------


def _refused(bench: Bench, path: Path, why: str, model: str = MODEL) -> None:
    calls = bench.calls
    before = bench.ledger.read_text() if bench.ledger.exists() else None
    with pytest.raises(Refused, match=why):
        bench.score(path, model)
    assert bench.calls == calls, "a refused run reached the model"
    assert (bench.ledger.read_text() if bench.ledger.exists() else None) == before


def test_a_second_attempt_is_refused_even_from_another_model(bench):
    path = bench.capture()
    bench.score(path)
    _refused(bench, path, "never replaced")
    _refused(bench, path, "never replaced", model="test:other")


def test_the_file_refuses_a_second_score_when_the_cache_is_gone(bench):
    path = bench.capture()
    bench.score(path)
    shutil.rmtree(agent_mod.CACHE_DIR)
    _refused(bench, path, "never replaced")


def test_a_run_of_the_tuned_corpus_is_refused_under_any_folder_name(bench):
    _refused(bench, bench.capture(30005725094, name="fresh"), "tuned on")


def test_a_renamed_copy_of_a_scored_run_is_refused(bench):
    bench.score(bench.capture())
    _refused(bench, bench.capture(name="something-else"), "never replaced")


@pytest.mark.parametrize("text", [None, "# only a comment\n"])
def test_without_the_tuned_list_nothing_is_scored(bench, text):
    bench.tuned.unlink()
    if text is not None:
        bench.tuned.write_text(text)
    _refused(bench, bench.capture(), "in-sample")


def test_a_run_this_model_already_answered_is_not_first_contact(bench):
    path = bench.capture()
    agent_mod.triage(path, model=MODEL)
    _refused(bench, path, "already answered")


def test_a_prompt_edit_does_not_make_an_answered_run_new(bench, monkeypatch):
    """The sequence the file exists to prevent: read a verdict, change the
    prompt because of it, then score the run as if it were unseen."""
    path = bench.capture()
    agent_mod.triage(path, model=MODEL)
    monkeypatch.setattr(agent_mod, "INSTRUCTIONS", agent_mod.INSTRUCTIONS + "\nOne more rule.")
    assert not agent_mod.is_answered(path, model=MODEL)
    _refused(bench, path, "already answered")


def test_a_cached_verdict_that_does_not_name_its_run_still_counts(bench):
    """One stored before verdicts named their run, found under its key."""
    path = bench.capture()
    agent_mod.triage(path, model=MODEL)
    [stored] = agent_mod.CACHE_DIR.glob("*.json")
    blob = json.loads(stored.read_text())
    stored.write_text(json.dumps({"verdict": blob["verdict"]}))
    _refused(bench, path, "already answered")


def test_another_runs_verdict_or_another_models_does_not_count(bench):
    agent_mod.triage(bench.capture(990002), model=MODEL)
    path = bench.capture()
    agent_mod.triage(path, model="test:other")
    assert bench.check(path) == "sweep__990001"


def test_a_line_that_cannot_be_read_stops_everything(bench):
    bench.score(bench.capture())
    with bench.ledger.open("a") as f:
        f.write('{"fixture": "x__1"}\n')
    _refused(bench, bench.capture(990002), "line 2")


# -- runs that end without a verdict ---------------------------------------


def _http(status: int, code: str | None = None) -> ModelHTTPError:
    return ModelHTTPError(status, MODEL, {"error": {"message": "no, org_abc123456", "code": code}})


def test_an_agent_that_never_gives_a_verdict_has_been_scored(bench):
    bench.script = ["I would rather talk about it"]
    path = bench.capture()
    c = bench.score(path)
    assert (c.first_try, c.repaired, c.every_citation_held) == ((0, 0), (0, 0), None)
    assert c.error
    _refused(bench, path, "never replaced")


#: What a real client raises for a 200 whose body is not a completion.
MALFORMED = UnexpectedModelBehavior(
    "Invalid response from openrouter chat completions endpoint, expected JSON data", "<html>"
)
#: A tool call cut off by the output token limit.
CUT_OFF = ModelResponse(parts=[ToolCallPart("get_logs", '{"job')], finish_reason="length")
#: The whole output budget spent on reasoning, and no answer.
ONLY_THOUGHT = ModelResponse(parts=[ThinkingPart("hmm")], finish_reason="length")


@pytest.mark.parametrize(
    ("script", "error"),
    [
        ([{"tool": "no_such_tool"}], "max retries"),
        ([CUT_OFF], "IncompleteToolCall"),
        ([ONLY_THOUGHT], "Model token limit"),
        ([{"tool": "get_logs"}, ONLY_THOUGHT], "Model token limit"),
    ],
    ids=["one tool's retries", "incomplete tool call", "only thought", "only thought midway"],
)
def test_a_tool_call_the_agent_never_gets_right_is_its_score(bench, script, error):
    """pydantic-ai's own exceptions, so a change of their wording shows here."""
    bench.script = script
    c = bench.score(bench.capture())
    assert c.every_citation_held is None and error in (c.error or "")


@pytest.mark.parametrize(
    "script",
    [
        [{"tool": "get_logs"}, _http(413), {"tool": "get_logs"}, _http(413)],
        [_http(400, "tool_use_failed")],
    ],
    ids=["outgrew the request cap", "unparseable tool call"],
)
def test_a_provider_error_the_agent_caused_is_its_score(bench, script):
    bench.script = script
    c = bench.score(bench.capture())
    assert c.error and "org_abc" not in c.error


@pytest.mark.parametrize(
    "script",
    [
        [_http(429)],
        [{"tool": "get_logs"}, _http(429)],
        [_http(401)],
        [{"tool": "get_logs"}, _http(503)],
        [_http(413)],
        [ModelAPIError(MODEL, "connection reset")],
        [{"tool": "get_logs"}, MALFORMED],
        [{"tool": "get_logs"}, ContentFilterError("Content filter triggered.")],
        [_answer(off=True), _http(429)],
        [_answer(off=True), _http(503)],
        [_answer(off=True), ModelAPIError(MODEL, "connection reset")],
        [_answer(off=True), MALFORMED],
    ],
    ids=[
        "quota", "quota midway", "bad key", "outage midway", "never read", "no connection",
        "malformed response midway", "content filter midway", "quota during repair",
        "outage during repair", "no connection during repair", "malformed response during repair",
    ],
)
def test_a_failure_of_the_provider_is_not_a_score(bench, script):
    bench.script = script
    path = bench.capture()
    with pytest.raises(type(script[-1])) as failed:
        bench.score(path)
    assert failed.value is script[-1]
    assert not bench.ledger.exists()
    assert not list(agent_mod.CACHE_DIR.glob("*.json")), "a verdict was left to refuse the retry"

    bench.script, bench.calls = [_answer()], 0
    c = bench.score(path)
    assert c.answered and c.first_try == (1, 1), "the run should still be open"


@pytest.mark.parametrize(
    "last",
    [_http(413), _http(400, "tool_use_failed"), "I would rather talk about it", ONLY_THOUGHT],
    ids=["outgrew the request cap", "unparseable tool call", "no more verdicts", "only thought"],
)
def test_a_repair_the_agent_cut_short_leaves_its_first_answer_as_the_score(bench, last):
    bench.script = [_answer(off=True), last]
    path = bench.capture()
    c = bench.score(path)
    assert (c.first_try, c.repaired, c.every_citation_held) == ((0, 1), (0, 1), False)
    assert c.error is None
    assert agent_mod.is_answered(path, model=MODEL)


# -- the number ------------------------------------------------------------


def _contact(n: int, first=(1, 1), repaired=(1, 1), model=MODEL, **kw) -> Contact:
    base = {
        "fixture": f"r__{n}", "model": model, "prompt": "p1", "code": "c", "date": "2026-12-30",
        "first_try": first, "repaired": repaired,
        "every_citation_held": repaired[0] == repaired[1], "error": None,
    }
    return Contact.model_validate({**base, **kw})


def test_the_rate_is_reported_with_its_wilson_interval():
    text = render([
        _contact(1, (1, 3), (3, 3)),
        _contact(2, (2, 2), (1, 2)),
        _contact(3, (0, 0), (0, 0), every_citation_held=None, error="gave up"),
    ])
    for verified in (3, 4):
        lo, hi = wilson(verified, 5)
        assert f"{verified}/5 = {verified / 5:.0%} (95% interval {lo:.0%} to {hi:.0%})" in text
    assert "runs answered: 2 of 3" in text
    assert "every citation sound: 1 of 2" in text
    assert "r__3 (gave up)" in text


def test_two_models_are_never_averaged():
    text = render([_contact(1), _contact(2, repaired=(0, 1), model="test:other")])
    assert "1/1" in text and "0/1" in text and "/2" not in text


def test_no_scores_is_said_rather_than_zero():
    assert "no run" in render([])


# -- the committed files ---------------------------------------------------


def test_the_tuned_list_is_the_corpus_of_the_last_in_sample_sweep():
    listed = [x for x in TUNED.read_text().splitlines() if x and not x.startswith("#")]
    swept = {s["fixture"] for s in json.loads(LAST_SWEEP.read_text())["scores"]}
    assert len(listed) == 43
    assert set(listed) == swept


def test_every_committed_score_reads_and_is_out_of_sample():
    """Holds with no file yet, and for every line added from here on."""
    ids = [c.fixture.rsplit("__", 1)[-1] for c in load_contacts()]
    assert len(ids) == len(set(ids))
    assert not [i for i in ids if f"__{i}\n" in TUNED.read_text()]


# -- the command -----------------------------------------------------------


def test_the_command_scores_then_refuses(bench, monkeypatch):
    monkeypatch.setattr(cli, "load_dotenv", lambda *a, **k: False)
    bench.capture()
    monkeypatch.chdir(bench.tmp)

    done = CliRunner().invoke(cli.app, ["first-contact", "sweep__990001", "-m", MODEL])
    assert done.exit_code == 0, done.output
    assert "after repair 1/1" in done.output and "95% interval" in done.output

    again = CliRunner().invoke(cli.app, ["first-contact", "sweep__990001", "-m", MODEL])
    assert again.exit_code == 1 and "refused" in again.output
    assert len(load_contacts(bench.ledger)) == 1

    shown = CliRunner().invoke(cli.app, ["first-contact"])
    assert shown.exit_code == 0 and "1/1" in shown.output


def test_the_command_pays_for_nothing_when_one_run_is_refused(bench, monkeypatch):
    monkeypatch.setattr(cli, "load_dotenv", lambda *a, **k: False)
    bench.capture()
    bench.capture(30005725094)
    monkeypatch.chdir(bench.tmp)
    done = CliRunner().invoke(
        cli.app, ["first-contact", "sweep__990001", "sweep__30005725094", "-m", MODEL]
    )
    assert done.exit_code == 1 and "tuned on" in done.output
    assert bench.calls == 0 and not bench.ledger.exists()


@pytest.mark.parametrize(
    "script", [[_http(429)], [_answer(off=True), _http(429)], [{"tool": "get_logs"}, MALFORMED]],
    ids=["quota", "quota during repair", "malformed response"],
)
def test_the_command_says_a_provider_failure_was_not_recorded(bench, monkeypatch, script):
    monkeypatch.setattr(cli, "load_dotenv", lambda *a, **k: False)
    bench.script = script
    bench.capture()
    monkeypatch.chdir(bench.tmp)
    done = CliRunner().invoke(cli.app, ["first-contact", "sweep__990001", "-m", MODEL])
    assert done.exit_code == 2 and "nothing recorded" in done.output
    assert not bench.ledger.exists()
