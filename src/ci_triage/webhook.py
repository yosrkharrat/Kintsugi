"""What a GitHub webhook delivery must be before either intake acts on it.

Signed with the shared secret, a `workflow_run` event, and a conclusion worth a
triage. Shared by the Temporal intake and the frozen SQLite engine
(`service.py`, ADR 0016).
"""

from __future__ import annotations

import hashlib
import hmac

from pydantic import BaseModel

from ci_triage.models import WorkflowRun

#: Run conclusions worth a triage. `cancelled` is left out: almost every
#: cancelled run was superseded by a newer push, and says nothing about the code.
TRIAGE_CONCLUSIONS = frozenset({"failure", "timed_out", "startup_failure"})


def verify_signature(secret: str, body: bytes, header: str | None) -> bool:
    """Check GitHub's `X-Hub-Signature-256` against the raw request body.

    Must be the raw bytes: re-serialising parsed JSON changes whitespace and key
    order, and the digest with it. Compared in constant time so the endpoint
    does not leak how many leading characters of a forged signature were right.
    """
    if not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header.removeprefix("sha256="))


class _Installation(BaseModel):
    id: int


class WorkflowRunEvent(BaseModel):
    action: str
    workflow_run: WorkflowRun
    installation: _Installation | None = None
