from src.database import pool
from src.errors import Problem
from src.models import datasets, handoff_events, runs


def readback(run_id, dataset_id, limit, offset):
    with pool.connection() as conn:
        if run_id is not None and runs.retrieve(conn, run_id) is None:
            raise Problem(404, "run_missing", "Run was not found.")
        if dataset_id is not None and datasets.retrieve(conn, dataset_id) is None:
            raise Problem(404, "dataset_missing", "Observation batch was not found.")
        return handoff_events.list_events(conn, run_id, dataset_id, limit, offset)
