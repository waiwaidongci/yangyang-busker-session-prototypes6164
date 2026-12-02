import csv
import io

from src.database import pool
from src.domain import handoff
from src.domain.contract import RESOURCE
from src.domain.revalidation import revalidate
from src.enums import ApprovalBasis, HandoffEventType, Verdict
from src.errors import Problem
from src.models import datasets, handoff_events, reviews, runs


def _load_release(conn, run_id):
    """Resolve a releasable run together with its approval basis."""
    run = runs.retrieve(conn, run_id, lock=True)
    if run is None:
        raise Problem(404, "run_missing", "Run was not found.")
    if run["superseded_at"] is not None:
        raise Problem(409, "handoff_suspended",
                      "Handoff is suspended: a withdrawal superseded this run. Use a current-revision refit.")
    if run["state"] != "succeeded" or run["report"] is None:
        raise Problem(409, "release_not_approved", "Publication requires a successful, approved run.")

    dataset = datasets.retrieve(conn, run["dataset_id"])
    if dataset is None or run["input_revision"] != dataset["revision"]:
        raise Problem(409, "handoff_suspended",
                      "Handoff is suspended: the batch has a newer revision than this run.")

    review = reviews.retrieve(conn, run_id)
    if review is not None and review["verdict"] == Verdict.APPROVE:
        basis = {
            "basis_type": ApprovalBasis.REVIEWER_APPROVAL.value,
            "basis_run_id": str(run["id"]),
            "basis_revision": run["input_revision"],
            "basis_reviewer": review["reviewer"],
            "review": review,
        }
        revalidation_result = None
    else:
        # No human signature on this refit: inherit the original approval only
        # when the revalidation evidence is unchanged and the gate still passes.
        baseline = runs.latest_human_approved(conn, run["dataset_id"], run["input_revision"])
        if baseline is None:
            raise Problem(409, "release_not_approved",
                          "This refit has no review and no prior approved run to inherit. It awaits reviewer re-signing.")
        revalidation_result = revalidate(run["report"], baseline)
        if not revalidation_result["eligible"]:
            raise Problem(409, "revalidation_failed",
                          "The refit changed the approval evidence; a reviewer must re-sign before handoff.")
        baseline_review = reviews.retrieve(conn, baseline["id"])
        basis = {
            "basis_type": ApprovalBasis.CARRIED_APPROVAL.value,
            "basis_run_id": str(baseline["id"]),
            "basis_revision": baseline["input_revision"],
            "basis_reviewer": baseline_review["reviewer"] if baseline_review else None,
            "review": None,
        }

    release = {
        "release_id": run_id,
        "resource": RESOURCE,
        "dataset_id": run["dataset_id"],
        "dataset_sha256": run["report"]["dataset_sha256"],
        "active_checksum": run["report"].get("active_checksum", run["report"]["dataset_sha256"]),
        "input_revision": run["input_revision"],
        "handoff": run["report"]["handoff"],
        "artifact": run["report"]["artifact"],
        "approval_basis": {key: value for key, value in basis.items() if key != "review"},
        "revalidation": revalidation_result,
        "review": basis["review"],
    }
    return run, release, basis


def _journal(conn, *, run, release, event_type, capacity, item_count, actor_id):
    basis = release["approval_basis"]
    return handoff_events.record(
        conn, run_id=run["id"], dataset_id=run["dataset_id"], event_type=event_type,
        input_revision=run["input_revision"], active_checksum=release["active_checksum"],
        dataset_sha256=release["dataset_sha256"], capacity=capacity, item_count=item_count,
        basis_type=basis["basis_type"], basis_run_id=basis["basis_run_id"],
        basis_revision=basis["basis_revision"], basis_reviewer=basis["basis_reviewer"],
        actor_id=actor_id,
    )


def publication(run_id, actor_id=None):
    with pool.connection() as conn:
        run, release, _basis = _load_release(conn, run_id)
        event = _journal(
            conn, run=run, release=release,
            event_type=HandoffEventType.RELEASE_MANIFEST.value,
            capacity=None, item_count=len(release["artifact"]["records"]), actor_id=actor_id,
        )
        release["handoff_event_id"] = event["id"]
    return release


def render_csv(release):
    artifact = release["artifact"]
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=artifact["columns"])
    writer.writeheader()
    for row in artifact["records"]:
        # Untrusted sample IDs and categories must not become spreadsheet formulas.
        safe = {
            key: "'" + value if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")) else value
            for key, value in row.items()
        }
        writer.writerow(safe)
    return buffer.getvalue()


def csv_publication(run_id, actor_id=None):
    with pool.connection() as conn:
        run, release, _basis = _load_release(conn, run_id)
        event = _journal(
            conn, run=run, release=release,
            event_type=HandoffEventType.RELEASE_CSV.value,
            capacity=None, item_count=len(release["artifact"]["records"]), actor_id=actor_id,
        )
    return release, event["id"]


def allocation(run_id, capacity, actor_id=None):
    with pool.connection() as conn:
        run, release, _basis = _load_release(conn, run_id)
        plan = handoff.plan(release["artifact"]["records"], capacity)
        event = _journal(
            conn, run=run, release=release,
            event_type=HandoffEventType.OBSERVATION_ROUNDS.value,
            capacity=capacity, item_count=len(plan["items"]), actor_id=actor_id,
        )
    return {
        **plan,
        "capacity": capacity,
        "release_id": release["release_id"],
        "dataset_sha256": release["dataset_sha256"],
        "active_checksum": release["active_checksum"],
        "input_revision": release["input_revision"],
        "approval_basis": release["approval_basis"],
        "action": release["handoff"]["action"],
        "handoff_event_id": event["id"],
    }
