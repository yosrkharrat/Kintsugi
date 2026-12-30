"""First contact: the one score a captured run gets before anyone tunes on it.

The 43 runs of the corpus are the ones the prompt, the excerpt anchors and the
repair hints were written against, so their citation rate says how well the
agent does on failures it was fitted to. A run captured later can answer the
other question, once: how the agent does on a run nobody has looked at. After
that score is read it can shape a change, and every later score of the same run
is in-sample again.

So the first score is appended to `reports/first-contact.jsonl`, one line a
run, and never rewritten. A run is refused when:

1. it is in `regression/tuned-corpus.txt`, the closed list of those 43. With
   the list missing or empty, every run is refused;
2. it already has a line, from whichever model: the file holds the first score
   the run ever got;
3. the verdict cache holds an answer from this model on it, under this prompt or
   an earlier one (`agent.ever_answered`; older verdicts are an exception, see
   the end).

Runs are compared by GitHub run id, so renaming a fixture changes nothing.

**A run that ends without a verdict.** What counts is whose failure it was:

* *The agent's*: it was answering, and ran out of retries, outgrew the request
  cap or never made a call the provider could parse. That is how the agent did
  on this run, so it is recorded, with the error and no citations. Leaving it
  out would let a run be asked again until it answers, and the file would then
  hold only the runs that go well.
* *The provider's*: a quota, an outage, a refused key, a response that is not a
  completion, or a first request that got no answer. That says nothing about the
  agent, so nothing is recorded and the run can be tried again.

The same line is drawn when a citation repair is cut short. If the agent did it,
its first answer stands as its repaired one too. If the provider did, there is
no telling what the repair would have given, so the first answer is dropped with
it, from the cache as well, and the run can be tried again.

What the rules cannot see:

* a verdict in another checkout's cache or a deleted one;
* a verdict stored before 2026-12-30, once the prompt has changed. It does not
  name its run, so it is recognised only while the prompt is the one it was
  given under;
* a run the agent already failed on through `eval`, `triage` or the dashboard.
  Only verdicts are cached, so that failure leaves no trace and the run can
  still get a clean first score;
* a person who read the log before the score was taken.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import UTC, date, datetime
from pathlib import Path

from pydantic import BaseModel, ConfigDict, ValidationError
from pydantic_ai.exceptions import (
    AgentRunError,
    IncompleteToolCall,
    ModelHTTPError,
    UnexpectedModelBehavior,
    UsageLimitExceeded,
)

from ci_triage import version
from ci_triage.agent import MODEL, _worth_another_attempt, ever_answered, spent_on, triage
from ci_triage.eval import _TOO_LARGE, _http_detail
from ci_triage.gate import wilson
from ci_triage.github import load_fixture

LEDGER = Path("reports/first-contact.jsonl")
TUNED = Path("regression/tuned-corpus.txt")


class Refused(Exception):
    """This run cannot have a first-contact score. The message says why."""


class Contact(BaseModel):
    """One line of the file: how the agent did on a run it had never met."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    #: `<repo>__<run id>`, from the run itself rather than its folder's name.
    fixture: str
    model: str
    #: Which agent it was (`version.versions()`, ADR 0014).
    prompt: str
    code: str
    #: The day it was scored, UTC.
    date: date
    #: (verified, cited) in the model's first answer, then in the verdict that
    #: came out of the citation check's repairs. (0, 0) without a verdict.
    first_try: tuple[int, int]
    repaired: tuple[int, int]
    #: Whether every citation of the final verdict held. None without a verdict.
    every_citation_held: bool | None
    #: Why there is no verdict, when there is none.
    error: str | None = None

    @property
    def answered(self) -> bool:
        return self.error is None


def _run_id(fixture: str) -> str:
    return fixture.rsplit("__", 1)[-1]


def load_contacts(ledger: Path = LEDGER) -> list[Contact]:
    """Every recorded first score, oldest first. Empty when there is no file."""
    if not ledger.exists():
        return []
    contacts = []
    for n, line in enumerate(ledger.read_text().splitlines(), start=1):
        if not line.strip():
            continue
        try:
            contacts.append(Contact.model_validate_json(line))
        except ValidationError as exc:
            # Skipping it would lose a score and let its run be scored twice.
            raise Refused(f"{ledger} line {n} is not a first-contact entry: {exc}") from None
    return contacts


def _tuned_ids(tuned: Path) -> set[str]:
    try:
        lines = [line.strip() for line in tuned.read_text().splitlines()]
    except OSError as exc:
        raise Refused(f"cannot tell which runs are in-sample: {exc}") from None
    ids = {_run_id(line) for line in lines if line and not line.startswith("#")}
    if not ids:
        raise Refused(f"cannot tell which runs are in-sample: {tuned} names none")
    return ids


def _refuse_a_second_score(fixture: str, ledger: Path) -> None:
    for c in load_contacts(ledger):
        if _run_id(c.fixture) == _run_id(fixture):
            raise Refused(
                f"{fixture} got its first score on {c.date} from {c.model}, "
                "and a first score is never replaced"
            )


def check_first_contact(
    path: Path, *, model: str = MODEL, ledger: Path = LEDGER, tuned: Path = TUNED
) -> str:
    """The run's name in the file, or `Refused` when it cannot have a line."""
    fixture = load_fixture(path)[0].slug
    if _run_id(fixture) in _tuned_ids(tuned):
        raise Refused(f"{fixture} is one of the runs the agent was tuned on ({tuned})")
    _refuse_a_second_score(fixture, ledger)
    if ever_answered(path, model=model):
        raise Refused(f"{model} has already answered {fixture}: its verdict is in the cache")
    return fixture


#: How pydantic-ai words exhausted retries, of the verdict and of any one tool,
#: and an output budget spent on reasoning with no answer after it. It raises
#: the same type for a response body that is not a completion, and only the
#: message tells them apart.
_GAVE_NO_ANSWER = re.compile(
    r"Exceeded maximum output retries|Tool .+ exceeded max retries"
    r"|Model token limit .+ exceeded before any response"
)


def _agents_own(exc: Exception) -> bool:
    """Whether what ended a run, or cut its repair short, was the agent's doing."""
    if isinstance(exc, ModelHTTPError) and exc.status_code != _TOO_LARGE:
        # Past the 413, this is true only of a tool call the provider could not
        # parse: the model answered, unusably.
        return _worth_another_attempt(exc)
    if isinstance(exc, UnexpectedModelBehavior) and not isinstance(exc, IncompleteToolCall):
        return _GAVE_NO_ANSWER.match(exc.message) is not None
    if isinstance(exc, ModelHTTPError | IncompleteToolCall | UsageLimitExceeded):
        return spent_on(exc) is not None
    return False


def _append(contact: Contact, ledger: Path) -> None:
    # Checked again here, so that no caller can write a second line and a score
    # taken in another terminal meanwhile is not doubled.
    _refuse_a_second_score(contact.fixture, ledger)
    ledger.parent.mkdir(parents=True, exist_ok=True)
    before = ledger.read_text() if ledger.exists() else ""
    # An editor may have dropped the last newline, and two entries on one line
    # would be neither.
    newline = "\n" if before and not before.endswith("\n") else ""
    with ledger.open("a") as f:
        f.write(f"{newline}{contact.model_dump_json()}\n")


def score_first_contact(
    path: Path, *, model: str = MODEL, ledger: Path = LEDGER, tuned: Path = TUNED
) -> Contact:
    """Ask the model about a run it has never met, and append how it did.

    Raises `Refused` before any call when the run cannot have a first score,
    and the provider's own error, with nothing recorded, when that is what
    ended it.
    """
    fixture = check_first_contact(path, model=model, ledger=ledger, tuned=tuned)
    agent = version.versions()
    first_try = repaired = (0, 0)
    held: bool | None = None
    error: str | None = None
    try:
        # The cache was just checked and holds nothing to serve. The verdict is
        # still stored in it, so a later eval reads this one for free.
        result = triage(path, model=model, cache=False, keep_first=_agents_own)
    except AgentRunError as exc:
        if not _agents_own(exc):
            raise
        error = (
            _http_detail(exc)
            if isinstance(exc, ModelHTTPError)
            else f"{type(exc).__name__}: {exc}"[:200]
        )
    else:
        repaired = (sum(c.ok for c in result.checks), len(result.checks))
        first_try = result.first_try or repaired
        held = result.evidence_ok
    contact = Contact(
        fixture=fixture,
        model=model,
        prompt=agent["prompt"],
        code=agent["code"],
        date=datetime.now(UTC).date(),
        first_try=first_try,
        repaired=repaired,
        every_citation_held=held,
        error=error,
    )
    _append(contact, ledger)
    return contact


def _rate(pairs: Sequence[tuple[int, int]]) -> str:
    verified, cited = sum(v for v, _ in pairs), sum(c for _, c in pairs)
    if not cited:
        return "no citations"
    lo, hi = wilson(verified, cited)
    return f"{verified}/{cited} = {verified / cited:.0%} (95% interval {lo:.0%} to {hi:.0%})"


def render(contacts: Sequence[Contact]) -> str:
    """The out-of-sample citation rate, for each model on its own.

    The interval treats citations as independent, as the gate's does. Those of
    one verdict are not quite, so over a handful of runs it is a little narrow.
    """
    if not contacts:
        return "no run has had a first-contact score yet"
    lines: list[str] = []
    for model in sorted({c.model for c in contacts}):
        mine = [c for c in contacts if c.model == model]
        answered = [c for c in mine if c.answered]
        prompts = list(dict.fromkeys(c.prompt for c in mine))
        lines += [
            f"out-of-sample, {model}",
            f"  runs answered: {len(answered)} of {len(mine)}",
            f"  citations verified, first answer: {_rate([c.first_try for c in answered])}",
            f"  citations verified, after repair: {_rate([c.repaired for c in answered])}",
            f"  verdicts with every citation sound: "
            f"{sum(bool(c.every_citation_held) for c in answered)} of {len(answered)}",
            f"  prompt version(s): {', '.join(prompts)}",
        ]
        lines += [f"  no verdict: {c.fixture} ({c.error})" for c in mine if not c.answered]
    return "\n".join(lines)
