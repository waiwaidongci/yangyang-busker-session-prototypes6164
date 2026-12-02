import json
import logging

from src.database import pool
from src.domain import algorithm, decision
from src.domain.contract import Parameters
from src.models import audit, datasets, runs


logger = logging.getLogger(__name__)


def _build_report(dataset, job):
    parameters = Parameters.model_validate(job["parameters"])
    if job["input_revision"] == 0 and not dataset["withdrawn_ids"]:
        result = algorithm.evaluate(dataset["rows"], parameters)
    else:
        result = algorithm.evaluate_revision(
            dataset["original_rows"], dataset["withdrawn_ids"], parameters,
        )
    records = result["records"]
    if not records or any(set(record) != set(records[0]) for record in records):
        raise ValueError("Calculation returned inconsistent output rows.")
    return {
        "dataset_sha256": dataset["checksum"],
        "active_checksum": dataset["active_checksum"],
        "input_revision": job["input_revision"],
        "observations": dataset["row_count"],
        "withdrawn_card_ids": list(dataset["withdrawn_ids"]),
        "metrics": result["metrics"],
        "diagnostics": result["diagnostics"],
        "handoff": decision.handoff(result),
        "artifact": {"columns": list(records[0]), "records": records},
    }


def _complete(job, dataset):
    """Run the calculation and persist it, rejecting stale late results."""
    report = None
    failure = None
    late_withdrawal = False
    try:
        report = _build_report(dataset, job)
        json.dumps(report, allow_nan=False)
    except ValueError as error:
        failure = str(error)[:300]
        report = None
    except Exception:
        logger.exception("Run %s failed", job["id"])
        failure = "Calculation failed. Review the runtime log and submit a new run."
        report = None

    with pool.connection() as conn:
        # Re-check at completion: a withdrawal confirmed while the calculation
        # was running must not let a late old result survive and restore handoff.
        current = datasets.retrieve(conn, job["dataset_id"])
        if report is not None and current is not None and current["revision"] != job["input_revision"]:
            late_withdrawal = True
            failure = ("A withdrawal was confirmed while this run was calculating; "
                       "the late result is discarded and cannot restore a handoff.")
            report = None
        saved = runs.finish(conn, job["id"], job["claim_token"], report, failure)
        if saved:
            details = {"attempt": job["attempts"]}
            if late_withdrawal:
                details["reason"] = "late_result_after_withdrawal"
            audit.record(conn, job["created_by"], "run.failed" if failure else "run.succeeded",
                         job["id"], details)


def process_one():
    with pool.connection() as conn:
        job = runs.claim(conn)
        if job is None:
            return False
        dataset = datasets.retrieve(conn, job["dataset_id"])

    # A withdrawal confirmed while this job was queued invalidates the input.
    # Failing here means the stale calculation never produces a report that
    # could be mistaken for a current, releasable result.
    if dataset is None or job["input_revision"] != dataset["revision"]:
        failure = ("The batch moved to a newer revision before this run started; "
                   "submit a fresh run against the current revision.")
        with pool.connection() as conn:
            saved = runs.finish(conn, job["id"], job["claim_token"], None, failure)
            if saved:
                audit.record(conn, job["created_by"], "run.failed", job["id"],
                             {"attempt": job["attempts"], "reason": "stale_revision"})
        return True

    _complete(job, dataset)
    return True
