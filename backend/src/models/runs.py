from uuid import uuid4

from psycopg.types.json import Jsonb


SUMMARY = "id, dataset_id, parameters, state, attempts, input_revision, created_at, finished_at, failure"


def enqueue(conn, data, actor, key, input_revision):
    params = Jsonb(data.parameters.model_dump())
    created = conn.execute(
        f"""INSERT INTO runs(id,dataset_id,parameters,created_by,request_key,input_revision)
        VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT(created_by,request_key) DO NOTHING RETURNING {SUMMARY}""",
        (uuid4(), data.dataset_id, params, actor, key, input_revision),
    ).fetchone()
    if created:
        return created, True
    existing = conn.execute(
        f"SELECT {SUMMARY} FROM runs WHERE created_by=%s AND request_key=%s", (actor, key),
    ).fetchone()
    return existing, False


def retrieve(conn, run_id, lock=False):
    statement = "SELECT * FROM runs WHERE id=%s FOR UPDATE" if lock else "SELECT * FROM runs WHERE id=%s"
    return conn.execute(statement, (run_id,)).fetchone()


def latest(conn, state, limit, offset):
    if state is None:
        query = f"SELECT {SUMMARY} FROM runs"
        args = ()
    else:
        query = f"SELECT {SUMMARY} FROM runs WHERE state=%s"
        args = (state,)
    return conn.execute(query + " ORDER BY created_at DESC,id DESC LIMIT %s OFFSET %s", (*args, limit, offset)).fetchall()


def claim(conn):
    job = conn.execute(
        """WITH candidate AS (
            SELECT id FROM runs
            WHERE state='queued' OR (state='running' AND lease_until<now() AND attempts<3)
            ORDER BY created_at,id FOR UPDATE SKIP LOCKED LIMIT 1
        ) UPDATE runs r SET state='running', attempts=r.attempts+1, claim_token=%s,
            lease_until=now()+interval '3 minutes'
        FROM candidate c WHERE r.id=c.id RETURNING r.*""", (uuid4(),),
    ).fetchone()
    if job is None:
        conn.execute(
            """UPDATE runs SET state='failed', failure='Worker lease expired three times.',
            finished_at=now(), claim_token=NULL, lease_until=NULL
            WHERE state='running' AND lease_until<now() AND attempts>=3"""
        )
    return job


def finish(conn, run_id, claim_token, report, failure):
    state = "failed" if failure else "succeeded"
    payload = Jsonb(report) if report is not None else None
    return conn.execute(
        """UPDATE runs SET state=%s, report=%s, failure=%s, finished_at=now(),
        lease_until=NULL, claim_token=NULL WHERE id=%s AND claim_token=%s AND state='running' RETURNING id""",
        (state, payload, failure, run_id, claim_token),
    ).fetchone()


def supersede(conn, dataset_id, reason):
    """Invalidate a batch's runs when a withdrawal lands.

    Queued jobs fail immediately so they never compute against a stale input.
    Previously succeeded runs keep their stored report as evidence, but
    ``superseded_at`` makes them ineligible for reviews and handoffs. Running
    jobs keep their lease on purpose: the worker's completion-time revision
    check discards the late result, and an expired lease plus the start-of-job
    guard covers workers that never finish.
    """
    conn.execute(
        """UPDATE runs SET state='failed', report=NULL, failure=%s,
            finished_at=COALESCE(finished_at, now()),
            superseded_at=COALESCE(superseded_at, now()),
            lease_until=NULL, claim_token=NULL
        WHERE dataset_id=%s AND superseded_at IS NULL AND state='queued'""",
        (reason, dataset_id),
    )
    conn.execute(
        """UPDATE runs SET superseded_at=now()
        WHERE dataset_id=%s AND superseded_at IS NULL AND state='succeeded'""",
        (dataset_id,),
    )


def latest_human_approved(conn, dataset_id, max_revision):
    """Newest run carrying a human 'approve' review at or below a revision.

    Superseded runs stay eligible as the approval baseline: the withdrawal
    suspends their own handoff, but the reviewer signature they carry is still
    the evidence a later refit may inherit.
    """
    return conn.execute(
        """SELECT r.* FROM runs r JOIN reviews v ON v.run_id=r.id
        WHERE r.dataset_id=%s AND r.input_revision<=%s AND v.verdict='approve'
        ORDER BY r.input_revision DESC, r.created_at DESC, r.id DESC LIMIT 1""",
        (dataset_id, max_revision),
    ).fetchone()
