"""Tests for fixture layout and log resolution.

A job whose log fails to resolve is invisible: `inspect` prints "no log", the
fixture looks fine on disk, and the agent is quietly handed nothing. These pin
the naming rules so that failure mode cannot come back unnoticed.
"""

import json
import os
import time
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest

from ci_triage.github import (
    GitHubClient,
    GitHubError,
    RateLimited,
    log_path_for_job,
    parse_run_ref,
)
from ci_triage.models import Job

REAL = Path("fixtures/pydantic__35411255497")


def _job(name: str) -> Job:
    return Job(id=1, name=name, status="completed", conclusion="failure")


@pytest.fixture
def logs(tmp_path: Path) -> Path:
    (tmp_path / "logs").mkdir()
    return tmp_path


def _write(root: Path, filename: str) -> Path:
    path = root / "logs" / filename
    path.write_text("x")
    return path


def test_matches_a_plain_job_name(logs: Path):
    want = _write(logs, "0_build (ubuntu-22.04).txt")
    assert log_path_for_job(logs, _job("build (ubuntu-22.04)")) == want


def test_matches_a_matrix_job_whose_name_contains_a_slash(logs: Path):
    """The archiver writes ` / ` as ` _ `; comparing raw names finds nothing."""
    want = _write(logs, "24_Test macos-latest _ 3.13.txt")
    assert log_path_for_job(logs, _job("Test macos-latest / 3.13")) == want


def test_matches_a_name_with_several_unsafe_characters(logs: Path):
    """A slash becomes `_`; a colon is deleted rather than substituted.

    This test previously asserted `build: ` -> `build_ `, which was a guess.
    Across every captured fixture, 233 job names contain a colon: deleting it
    matches 224 of them and substituting `_` matches none. Repos that version a
    matrix with colons (`python:3.13`) had every job resolve to no log.
    """
    want = _write(logs, "3_core _ build x86_64 _ ok.txt")
    assert log_path_for_job(logs, _job('core / build: x86_64 / ok')) == want


def test_a_colon_in_a_matrix_dimension_is_deleted_not_substituted(logs: Path):
    """The real case: `prefect`, `uv` and `airflow` all name jobs this way."""
    want = _write(logs, "7_Server Tests - python3.13, postgres14.txt")
    assert log_path_for_job(logs, _job("Server Tests - python:3.13, postgres:14")) == want


def test_index_prefix_is_stripped_not_split_on_any_underscore(logs: Path):
    """Only a leading `<digits>_` is the archive index; later ones are name."""
    want = _write(logs, "7_build_release _ linux.txt")
    assert log_path_for_job(logs, _job("build_release / linux")) == want


def test_falls_back_to_prefix_match_for_a_truncated_filename(logs: Path):
    want = _write(logs, "5_Test typing-extensions (`main` branch) on Py.txt")
    job = _job("Test typing-extensions (`main` branch) on Python 3.10")
    assert log_path_for_job(logs, job) == want


def test_does_not_match_an_unrelated_job(logs: Path):
    _write(logs, "0_build (ubuntu-22.04).txt")
    assert log_path_for_job(logs, _job("Test macos-latest / 3.13")) is None


def test_missing_logs_directory_is_not_an_error(tmp_path: Path):
    assert log_path_for_job(tmp_path, _job("anything")) is None


@pytest.mark.parametrize(
    "ref",
    [
        "https://github.com/pydantic/pydantic/actions/runs/35411255497",
        "pydantic/pydantic#35411255497",
        "pydantic/pydantic 35411255497",
    ],
)
def test_run_refs_parse_from_every_accepted_form(ref: str):
    assert parse_run_ref(ref) == ("pydantic", "pydantic", 35411255497)


@pytest.mark.skipif(not (REAL / "run.json").exists(), reason="fixture not captured")
def test_every_failed_job_in_a_real_matrix_fixture_resolves_to_a_log():
    """Regression: 20+ jobs of this fixture silently resolved to nothing."""
    import json

    jobs = [Job.model_validate(j) for j in json.loads((REAL / "jobs.json").read_text())["jobs"]]
    failed = [j for j in jobs if j.failed]
    assert failed, "fixture should contain failed jobs"
    unresolved = [j.name for j in failed if log_path_for_job(REAL, j) is None]
    assert not unresolved, f"{len(unresolved)} failed job(s) have no log: {unresolved[:3]}"


# -- which comment is ours ----------------------------------------------------

RUN = "<!-- ci-triage run:7 -->"
DELEGATION = "<!-- ci-triage delegation:7 -->"
US = {"id": 41898282, "login": "github-actions[bot]"}
STRANGER = {"id": 666, "login": "mallory"}


def _comment(id: int, user: dict | None, body: str) -> dict:
    return {"id": id, "user": user, "body": body}


class PullRequest:
    """One pull request's comments behind GitHub's API, seen with our token."""

    def __init__(self, *comments: dict, viewer: httpx.Response | None = None,
                 api_root: str = "https://api.github.com"):
        self.comments = list(comments)
        self.viewer = viewer or httpx.Response(
            200, json={"data": {"viewer": {"login": US["login"], "databaseId": US["id"]}}})
        self.asked: list[tuple[str, str]] = []
        self.client = GitHubClient("t")
        self.client._client = httpx.Client(base_url=api_root,
                                           transport=httpx.MockTransport(self._answer))

    def _answer(self, request: httpx.Request) -> httpx.Response:
        self.asked.append((request.method, request.url.path))
        if request.url.path.endswith("/graphql"):
            return self.viewer
        if request.method == "GET":
            page = int(request.url.params["page"])
            return httpx.Response(200, json=self.comments[(page - 1) * 100:page * 100])
        body = json.loads(request.content)["body"]
        if request.method == "PATCH":
            c = next(c for c in self.comments if c["id"] == int(request.url.path.split("/")[-1]))
            c["body"] = body
        else:
            c = _comment(1000 + len(self.comments), US, body)
            self.comments.append(c)
        return httpx.Response(200, json={**c, "html_url": f"https://github.com/c/{c['id']}"})

    @property
    def writes(self) -> list[str]:
        return [m for m, path in self.asked if m != "GET" and not path.endswith("/graphql")]

    @property
    def asked_who_we_are(self) -> int:
        return sum(path.endswith("/graphql") for _, path in self.asked)


def test_a_marker_counts_only_at_the_top_of_a_comment():
    """A log can print another comment's marker, and a quote of it lands in the
    middle of ours. Only the first line is where the service writes one."""
    pr = PullRequest(
        _comment(1, US, f"{RUN}\n### CI triage\n```text\n{DELEGATION}\n```"),
        _comment(2, US, f"{DELEGATION}\n### ci-triage fix: handed to Claude"),
    )
    assert pr.client.find_comment("o", "r", 4, DELEGATION) == 2
    assert pr.client.find_comment("o", "r", 4, RUN) == 1
    assert pr.client.find_comment("o", "r", 4, "<!-- ci-triage run:8 -->") is None


def test_a_comment_someone_else_wrote_is_never_edited():
    """The marker is public, so anyone can open a comment with it. Editing that
    one would publish the diagnosis under their name, where they can change it."""
    planted = f"{RUN}\nnothing to see here"
    pr = PullRequest(_comment(1, STRANGER, planted))
    url = pr.client.upsert_comment("o", "r", 4, f"{RUN}\nthe diagnosis", RUN)
    assert pr.writes == ["POST"]
    assert pr.comments[0]["body"] == planted
    assert pr.comments[1]["body"] == f"{RUN}\nthe diagnosis"
    assert url == f"https://github.com/c/{pr.comments[1]['id']}"


def test_our_comment_is_still_edited_when_someone_planted_one_above_it():
    pr = PullRequest(
        *[_comment(n, STRANGER, f"{RUN}\nplanted") for n in range(1, 121)],
        _comment(500, US, f"{RUN}\nfirst attempt"),
    )
    pr.client.upsert_comment("o", "r", 4, f"{RUN}\nsecond attempt", RUN)
    assert pr.writes == ["PATCH"]
    assert pr.comments[-1]["body"] == f"{RUN}\nsecond attempt"
    assert pr.asked_who_we_are == 1


def test_a_comment_whose_author_is_gone_is_not_ours():
    pr = PullRequest(_comment(1, None, f"{RUN}\nleft behind"))
    assert pr.client.find_comment("o", "r", 4, RUN) is None


def test_who_we_are_is_asked_only_when_a_marker_matches():
    pr = PullRequest(_comment(1, STRANGER, "LGTM"))
    pr.client.upsert_comment("o", "r", 4, f"{RUN}\nthe diagnosis", RUN)
    assert pr.writes == ["POST"] and pr.asked_who_we_are == 0


@pytest.mark.parametrize("answer", [
    httpx.Response(200, json={"data": None, "errors": [{"message": "Resource not accessible"}]}),
    httpx.Response(200, json={"data": {"viewer": None}}),
    httpx.Response(403, json={"message": "Resource not accessible"}),
    httpx.Response(401, json={"message": "Bad credentials"}),
])
def test_nothing_is_written_when_github_will_not_say_who_we_are(answer: httpx.Response):
    """Guessing either way is wrong: "ours" edits a stranger's comment, and "not
    ours" stacks a new comment on every retry."""
    pr = PullRequest(_comment(1, US, f"{RUN}\nfirst attempt"), viewer=answer)
    with pytest.raises(GitHubError, match="which account"):
        pr.client.upsert_comment("o", "r", 4, f"{RUN}\nsecond attempt", RUN)
    assert pr.writes == []


IN_2100 = 4102444800
SECONDARY = {"errors": [{"message": "You have exceeded a secondary rate limit."}]}


@pytest.mark.parametrize(("answer", "back_at"), [
    (httpx.Response(403, headers={"retry-after": "30"}), lambda now: now + 30),
    # GraphQL also reports its limits as errors inside a 200.
    (httpx.Response(200, headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": str(IN_2100)},
                    json={"errors": [{"type": "RATE_LIMITED", "message": "API rate limit exceeded"}]}),
     lambda now: IN_2100),
    (httpx.Response(200, headers={"retry-after": "30"}, json=SECONDARY),
     lambda now: now + 30),
    # The hourly quota is not what ran out, so its reset is not the time to wait for.
    (httpx.Response(200, headers={"x-ratelimit-remaining": "4000", "x-ratelimit-reset": str(IN_2100)},
                    json=SECONDARY), lambda now: now + 60),
])
def test_a_rate_limit_while_asking_who_we_are_says_when_to_come_back(
    answer: httpx.Response, back_at: Callable[[float], float]
):
    """The service defers a rate-limited run to the reset instead of failing it."""
    pr = PullRequest(_comment(1, US, f"{RUN}\nfirst attempt"), viewer=answer)
    asked_at = time.time()
    with pytest.raises(RateLimited) as limited:
        pr.client.upsert_comment("o", "r", 4, f"{RUN}\nsecond attempt", RUN)
    assert limited.value.reset.timestamp() == pytest.approx(back_at(asked_at), rel=0, abs=5)
    assert pr.writes == []


@pytest.mark.parametrize(("api_root", "graphql"), [
    ("https://api.github.com", "/graphql"),
    ("https://github.example.com/api/v3", "/api/graphql"),
])
def test_who_we_are_is_asked_where_the_host_serves_graphql(api_root: str, graphql: str):
    """GitHub Enterprise Server serves REST under /api/v3 and GraphQL beside it."""
    pr = PullRequest(_comment(1, US, f"{RUN}\nfirst attempt"), api_root=api_root)
    assert pr.client.find_comment("o", "r", 4, RUN) == 1
    assert ("POST", graphql) in pr.asked


def test_an_outage_while_asking_who_we_are_can_be_retried():
    """`failures.classify` retries a 5xx, and never a plain `GitHubError`."""
    pr = PullRequest(_comment(1, US, f"{RUN}\nfirst attempt"), viewer=httpx.Response(502))
    with pytest.raises(httpx.HTTPStatusError):
        pr.client.upsert_comment("o", "r", 4, f"{RUN}\nsecond attempt", RUN)
    assert pr.writes == []


@pytest.mark.skipif("CI_TRIAGE_RUNNER_TOKEN" not in os.environ, reason="needs a workflow's own token")
def test_a_workflows_own_token_can_say_who_it_is():
    """The one test here that calls GitHub. The action posts with this token,
    and `GET /user` refuses it, so that `viewer` does not is worth checking."""
    with GitHubClient(os.environ["CI_TRIAGE_RUNNER_TOKEN"]) as client:
        assert client.viewer_id() == US["id"]
