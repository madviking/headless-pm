"""Read task handoffs and open a recorded proof within the operator's proof directory."""

import os
import stat
from contextlib import ExitStack, contextmanager
from datetime import datetime
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel
from sqlmodel import Session, select

from src.models.assignment import AssignmentDispatch, AssignmentHold, AssignmentLease, AssignmentReconciliation
from src.models.execution import ExecutionAttempt
from src.models.identity import Identity
from src.models.models import Task
from src.models.orchestrator import OrchestratorSession
from src.models.submission import TaskSubmission
from src.models.task_planning import TaskPlan
from src.services.execution import ExecutionView, aware, task_executions
from src.services.orchestrator_inventory import INVENTORY_TTL
from src.services.submission import SubmissionHistoryEntry, task_submissions

MAX_PROOF_BYTES = 10 * 1024 * 1024


class TaskOwnership(BaseModel):
    actor_id: int
    run_id: str
    assignment_id: str
    state: Literal["reserved", "claimed", "expired", "unknown"]
    expires_at: datetime | None
    inventory: Literal["live", "stale", "unknown"]
    cause: str | None


class ProofStatus(BaseModel):
    state: Literal["file", "link", "inaccessible", "optional", "missing"]
    url: str | None = None


class TaskDetail(BaseModel):
    task_id: int
    title: str
    status: str
    blocker: str | None
    ownership: TaskOwnership | None
    actor_names: dict[int, str]
    executions: list[ExecutionView]
    submissions: list[SubmissionHistoryEntry]
    proofs: dict[int, ProofStatus]


@contextmanager
def open_proof_file(reference: str):
    """Resolve only regular files in the explicitly configured proof directory."""
    configured = os.getenv("DASHBOARD_PROOF_ROOT")
    if not configured or not Path(configured).is_absolute():
        raise FileNotFoundError
    root = Path(configured)
    path = Path(reference)
    if path.is_absolute():
        path = path.relative_to(root)
    if not path.parts or ".." in path.parts or not hasattr(os, "O_NOFOLLOW"):
        raise ValueError("Invalid proof path")
    directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    with ExitStack() as stack:
        directory = os.open(root, directory_flags)
        stack.callback(os.close, directory)
        for part in path.parts[:-1]:
            directory = os.open(part, directory_flags, dir_fd=directory)
            stack.callback(os.close, directory)
        proof = stack.enter_context(os.fdopen(os.open(
            path.name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=directory,
        ), "rb"))
        info = os.fstat(proof.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_PROOF_BYTES:
            raise OSError("Unservable proof file")
        yield proof


def is_local_reference(reference: str) -> bool:
    return not reference.startswith("//") and not urlsplit(reference).scheme


def proof_status(submission: SubmissionHistoryEntry) -> ProofStatus:
    reference = submission.proof_ref
    if reference is None:
        return ProofStatus(state="missing" if submission.proof_required else "optional")
    try:
        if is_local_reference(reference):
            with open_proof_file(reference):
                return ProofStatus(state="file")
        # External links are never requested by the service.
        url = urlsplit(reference)
        if (url.scheme in {"http", "https"} and url.hostname and url.username is None
                and url.password is None and "\\" not in reference
                and not any(character.isspace() or ord(character) < 32 for character in reference)):
            return ProofStatus(state="link", url=reference)
    except (OSError, ValueError):
        pass
    return ProofStatus(state="inaccessible")


def read_file_proof(session: Session, task_id: int, submission_id: int) -> bytes | None:
    submission = session.exec(select(TaskSubmission).join(ExecutionAttempt).where(
        TaskSubmission.execution_id == submission_id, ExecutionAttempt.task_id == task_id,
        ExecutionAttempt.kind == "worker",
    )).one_or_none()
    reference = submission and submission.body.get("proof_ref")
    try:
        if not reference or not is_local_reference(reference):
            return None
        with open_proof_file(reference) as proof:
            data = proof.read(MAX_PROOF_BYTES + 1)
        return data if len(data) <= MAX_PROOF_BYTES else None
    except (OSError, ValueError):
        return None


def read_ownership(session: Session, task_id: int, now: datetime) -> TaskOwnership | None:
    current = session.exec(
        select(AssignmentHold, AssignmentDispatch, AssignmentLease)
        .join(AssignmentDispatch, AssignmentDispatch.id == AssignmentHold.dispatch_id)
        .outerjoin(AssignmentLease, AssignmentLease.dispatch_id == AssignmentDispatch.id)
        .where(AssignmentHold.task_id == task_id)
    ).one_or_none()
    if current is None:
        return None
    hold, dispatch, lease = current
    claimed = dispatch.claimed_at is not None
    expires = (lease.expires_at if lease else None) if claimed else dispatch.expires_at
    owner_inventory = session.exec(
        select(OrchestratorSession.refreshed_at)
        .outerjoin(AssignmentReconciliation,
                   (AssignmentReconciliation.dispatch_id == dispatch.id)
                   & (AssignmentReconciliation.orchestrator_id == OrchestratorSession.identity_id)
                   & (AssignmentReconciliation.session_key == OrchestratorSession.session_key)
                   & (AssignmentReconciliation.outcome == "observed"))
        .where(OrchestratorSession.identity_id == dispatch.orchestrator_id,
               (OrchestratorSession.session_key == dispatch.session_key)
               | (AssignmentReconciliation.dispatch_id.is_not(None)))
        .order_by(OrchestratorSession.refreshed_at.desc())
        .limit(1)
    ).first()
    inventory = ("unknown" if owner_inventory is None else
                 "live" if owner_inventory > now - INVENTORY_TTL else "stale")
    cause = None
    if expires is None or (not claimed and lease is not None):
        state = "unknown"
        cause = "Assignment expiry could not be verified."
    elif expires <= now:
        state = "expired"
        cause = ("Worker claim expired. Recovery is required." if claimed else
                 "Reservation expired before the worker claimed it. Recovery is required.")
    else:
        state = "claimed" if claimed else "reserved"

    return TaskOwnership(actor_id=hold.worker_identity_id, run_id=dispatch.run_id, assignment_id=dispatch.id,
                         state=state, expires_at=aware(expires), inventory=inventory, cause=cause)


def read_task_detail(session: Session, task: Task, now: datetime) -> TaskDetail:
    plan = session.get(TaskPlan, task.id)
    executions = task_executions(session, task.id) if plan else []
    submissions = task_submissions(session, task.id) if plan else []
    proofs = {entry.execution_id: proof_status(entry) for entry in submissions}
    ownership = read_ownership(session, task.id, now) if plan else None
    ids = {execution.actor_id for execution in executions}
    if ownership:
        ids.add(ownership.actor_id)
    names = {}
    if ids:
        names = {identity_id: name for identity_id, name in session.exec(
            select(Identity.id, Identity.name).where(Identity.id.in_(ids))
        )}
    blocker = plan.blocker if plan else None
    if task.status == "dev_done" and submissions and submissions[-1].review is None and ownership is None:
        blocker = blocker or "The latest submission is waiting for an independent reviewer."
    for submission in submissions:
        submission.proof_ref = None
    for execution in executions:
        for report in execution.reports:
            report.proof_ref = None
    return TaskDetail(task_id=task.id, title=task.title, status=task.status, blocker=blocker, ownership=ownership,
                      actor_names=names, executions=executions, submissions=submissions, proofs=proofs)
