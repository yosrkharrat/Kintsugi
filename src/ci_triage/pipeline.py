"""How the service is configured, and everything it does to the outside world.

`Pipeline` is the seam: GitHub, the agent, the planner and the sandbox, behind
one interface a test can fake. `GitHubPipeline` is the real one, built from
`Settings`. The Temporal activities and the frozen SQLite engine (`service.py`,
ADR 0016) both run on it.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from ci_triage.delegate import MODES, PullInfo
from ci_triage.fixrun import CLAUDE_SAID, DISPATCH_EVENT, brief_inputs
from ci_triage.github import AppAuth, GitHubClient, GitHubError, save_fixture
from ci_triage.guard import ChangedFile
from ci_triage.models import Job, Verdict, WorkflowRun

if TYPE_CHECKING:
    from ci_triage.agent import TriageResult
    from ci_triage.planner import PlanResult
    from ci_triage.sandbox import PatchTrial
    from ci_triage.store import RunRecord


@dataclass(frozen=True)
class Settings:
    webhook_secret: str
    #: Off unless asked for. Posting on a pull request is visible to everyone
    #: watching it; a misconfigured service should fail quiet, not loud.
    post_comments: bool = False
    model: str | None = None
    db_path: Path = Path(".ci-triage/service.db")
    capture_root: Path = Path(".ci-triage/runs")
    github_token: str | None = None
    app_id: str | None = None
    app_private_key: str | None = field(default=None, repr=False)
    trace: bool = False
    #: Bearer token for the review endpoints. Unset, they are switched off:
    #: approving posts on a pull request, so it must not be open to anyone who
    #: can reach /runs.
    review_token: str | None = field(default=None, repr=False)
    #: `docker` lets the agent reproduce a failure before answering. Off by
    #: default: it runs a stranger's code, if contained, on this machine.
    sandbox: str | None = None
    sandbox_image: str | None = None
    #: On the Temporal engine, the sandbox checks a verdict after it is given;
    #: this also hands it to the agent as a tool while it diagnoses, which
    #: spends model requests on every run.
    sandbox_tool: bool = False
    #: Hand an eligible regression to Claude: `off`, `review` (a person
    #: approves each one) or `auto`. Off by default: it gives an agent write
    #: access to a branch of the repository.
    delegate: str = "off"
    delegate_attempts: int = 2
    #: How long a dispatched attempt may go without a CI run to judge it.
    delegate_deadline: timedelta = timedelta(hours=2)
    #: How long a proposal waits for a person before it is dropped as stale.
    proposal_deadline: timedelta = timedelta(hours=24)
    #: Where a connected repo's webhook posts: the public URL the intake is
    #: reached by (on the Mac, the smee.io channel). Unset, repos cannot be
    #: connected from the dashboard.
    hook_url: str | None = None

    @classmethod
    def from_env(cls, *, webhook: bool = True) -> Settings:
        """`webhook=False` for a process that never receives one (the Temporal
        worker), which then needs no webhook secret."""
        secret = os.environ.get("GITHUB_WEBHOOK_SECRET", "")
        if webhook and not secret:
            # An unsigned endpoint lets anyone on the internet queue a triage,
            # which spends model quota and posts comments. Refuse to start.
            raise RuntimeError("GITHUB_WEBHOOK_SECRET is not set")
        delegate = (os.environ.get("CI_TRIAGE_DELEGATE") or "off").lower()
        if delegate not in MODES:
            raise RuntimeError(f"CI_TRIAGE_DELEGATE must be one of {', '.join(MODES)}, not {delegate!r}")
        key = os.environ.get("GITHUB_APP_PRIVATE_KEY")
        if key is None and (key_file := os.environ.get("GITHUB_APP_PRIVATE_KEY_FILE")):
            key = Path(key_file).read_text()
        return cls(
            webhook_secret=secret,
            post_comments=os.environ.get("CI_TRIAGE_POST_COMMENTS", "").lower() in {"1", "true", "yes"},
            model=os.environ.get("CI_TRIAGE_MODEL") or None,
            db_path=Path(os.environ.get("CI_TRIAGE_DB", ".ci-triage/service.db")),
            capture_root=Path(os.environ.get("CI_TRIAGE_CAPTURES", ".ci-triage/runs")),
            github_token=os.environ.get("GITHUB_TOKEN") or None,
            app_id=os.environ.get("GITHUB_APP_ID") or None,
            app_private_key=key,
            trace=_tracing_configured(),
            review_token=os.environ.get("CI_TRIAGE_REVIEW_TOKEN") or None,
            sandbox=os.environ.get("CI_TRIAGE_SANDBOX") or None,
            sandbox_image=os.environ.get("CI_TRIAGE_SANDBOX_IMAGE") or None,
            sandbox_tool=os.environ.get("CI_TRIAGE_SANDBOX_TOOL", "").lower() in {"1", "true", "yes"},
            delegate=delegate,
            delegate_attempts=int(os.environ.get("CI_TRIAGE_DELEGATE_ATTEMPTS") or 2),
            delegate_deadline=timedelta(
                minutes=int(os.environ.get("CI_TRIAGE_DELEGATE_DEADLINE_MINUTES") or 120)
            ),
            hook_url=os.environ.get("CI_TRIAGE_HOOK_URL") or os.environ.get("CI_TRIAGE_SMEE_URL")
            or None,
        )


def _tracing_configured() -> bool:
    from ci_triage.agent import tracing_configured

    return tracing_configured()


class Target(Protocol):
    """Anything that names a repository and the installation that can reach it:
    a run record or a delegation."""

    @property
    def repo(self) -> str: ...
    @property
    def installation(self) -> int | None: ...
    @property
    def owner_repo(self) -> tuple[str, str]: ...


class Pipeline(Protocol):
    def capture(self, record: RunRecord) -> Path: ...
    def triage(self, fixture: Path) -> TriageResult: ...
    def pulls(self, record: RunRecord, run: WorkflowRun) -> list[int]: ...
    def post(self, record: Target, number: int, body: str, marker: str) -> str: ...
    # Delegation.
    def pull(self, on: Target, number: int) -> PullInfo: ...
    def dispatch(self, on: Target, payload: dict) -> None: ...
    def branch_head(self, on: Target, branch: str) -> str | None: ...
    def open_fix_pr(self, on: Target, *, head: str, base: str, title: str, body: str) -> int: ...
    def get_run(self, on: Target, run_id: int) -> WorkflowRun: ...
    def jobs(self, on: Target, run_id: int) -> list[Job]: ...
    def compare(self, on: Target, base: str, head: str) -> tuple[list[ChangedFile], bool]: ...
    def try_fix(self, on: Target, sha: str, command: str, base: str, head: str,
                setup: str = "") -> PatchTrial | None: ...
    def claude_said(self, on: Target, run_id: int) -> str | None: ...
    def plan(self, on: Target, run: WorkflowRun, verdict: Verdict, fixture: Path) -> PlanResult: ...


class GitHubPipeline:
    """The real thing: GitHub for capture and comments, the agent for the verdict."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.app = (
            AppAuth(settings.app_id, settings.app_private_key)
            if settings.app_id and settings.app_private_key
            else None
        )
        if self.app is None and not settings.github_token:
            raise RuntimeError(
                "no GitHub credentials: set GITHUB_APP_ID and GITHUB_APP_PRIVATE_KEY(_FILE), "
                "or GITHUB_TOKEN"
            )

    def _client(self, record: Target) -> GitHubClient:
        if self.app is not None and record.installation is not None:
            return GitHubClient(self.app.token(record.installation))
        if self.settings.github_token:
            return GitHubClient(self.settings.github_token)
        raise GitHubError(f"{record.repo}: delivery carried no installation id and no GITHUB_TOKEN is set")

    def capture(self, record: RunRecord) -> Path:
        owner, repo = record.owner_repo
        with self._client(record) as client:
            return save_fixture(
                client, owner, repo, record.run_id, root=self.settings.capture_root, overwrite=True
            )

    def triage(self, fixture: Path) -> TriageResult:
        from ci_triage.agent import MODEL, triage
        from ci_triage.sandbox import make_sandbox

        s = self.settings
        sandbox = make_sandbox(s.sandbox, image=s.sandbox_image) if s.sandbox else None
        return triage(fixture, model=s.model or MODEL, trace=s.trace, sandbox=sandbox)

    def pulls(self, record: RunRecord, run: WorkflowRun) -> list[int]:
        if run.pull_requests:
            return [p.number for p in run.pull_requests]
        owner, repo = record.owner_repo
        with self._client(record) as client:
            return client.open_pulls_for_commit(owner, repo, run.head_sha)

    def post(self, record: Target, number: int, body: str, marker: str) -> str:
        owner, repo = record.owner_repo
        with self._client(record) as client:
            return client.upsert_comment(owner, repo, number, body, marker)

    def pull(self, on: Target, number: int) -> PullInfo:
        owner, repo = on.owner_repo
        with self._client(on) as client:
            return PullInfo.from_api(client.get_pull(owner, repo, number))

    def dispatch(self, on: Target, payload: dict) -> None:
        owner, repo = on.owner_repo
        with self._client(on) as client:
            client.repository_dispatch(owner, repo, DISPATCH_EVENT, payload)

    def branch_head(self, on: Target, branch: str) -> str | None:
        owner, repo = on.owner_repo
        with self._client(on) as client:
            return client.branch_head(owner, repo, branch)

    def open_fix_pr(self, on: Target, *, head: str, base: str, title: str, body: str) -> int:
        owner, repo = on.owner_repo
        with self._client(on) as client:
            # A PR left from a process that died after opening it is reused.
            if existing := client.pulls_for_branch(owner, repo, head, base):
                return existing[0]
            return client.create_pull(owner, repo, head=head, base=base, title=title, body=body)

    def get_run(self, on: Target, run_id: int) -> WorkflowRun:
        owner, repo = on.owner_repo
        with self._client(on) as client:
            return client.get_run(owner, repo, run_id)[0]

    def jobs(self, on: Target, run_id: int) -> list[Job]:
        owner, repo = on.owner_repo
        with self._client(on) as client:
            return client.get_jobs(owner, repo, run_id)[0]

    def compare(self, on: Target, base: str, head: str) -> tuple[list[ChangedFile], bool]:
        owner, repo = on.owner_repo
        with self._client(on) as client:
            payload = client.compare(owner, repo, base, head)
        files = [ChangedFile.from_api(f) for f in payload.get("files") or []]
        # The API reports no "truncated" flag; it just stops at 300 files.
        return files, len(files) >= 300

    def claude_said(self, on: Target, run_id: int) -> str | None:
        """Claude's final message on a fix run, from the annotation the workflow leaves.

        The action hides Claude's messages from the log, and a run's summary page
        has no API, so the fix workflow writes the last message as a notice
        annotation titled `CLAUDE_SAID`. None when there is none.
        """
        owner, repo = on.owner_repo
        with self._client(on) as client:
            for job in client.get_jobs(owner, repo, run_id)[0]:
                for note in client.annotations(owner, repo, job.id):
                    if note.get("title") == CLAUDE_SAID:
                        return str(note.get("message") or "")[:2000] or None
        return None

    def plan(self, on: Target, run: WorkflowRun, verdict: Verdict, fixture: Path) -> PlanResult:
        """Plan the fix, reading the source at the run's commit from GitHub."""
        from ci_triage.agent import MODEL
        from ci_triage.planner import GitHubSource, make_plan
        from ci_triage.tools import TriageContext

        command, files = brief_inputs(fixture)
        diff = TriageContext(fixture).get_diff()
        owner, repo = on.owner_repo
        with self._client(on) as client:
            source = GitHubSource(client, owner, repo, run.head_sha)
            return make_plan(run, verdict, source, diff=diff, failing_command=command,
                             files=files, model=self.settings.model or MODEL)

    def try_fix(self, on: Target, sha: str, command: str, base: str, head: str,
                setup: str = "") -> PatchTrial | None:
        """Reproduce at the original commit, then with the fix applied (Phase 8).

        None when no sandbox is configured.
        """
        if not self.settings.sandbox:
            return None
        from ci_triage.sandbox import make_sandbox, try_patch

        owner, repo = on.owner_repo
        with self._client(on) as client:
            patch = client.compare_diff(owner, repo, base, head)
        sandbox = make_sandbox(self.settings.sandbox, image=self.settings.sandbox_image)
        return try_patch(sandbox, f"https://github.com/{owner}/{repo}", sha, command, patch,
                         setup=setup)
