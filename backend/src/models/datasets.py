from uuid import uuid4

from psycopg.types.json import Jsonb


SUMMARY = "id, name, checksum, row_count, revision, active_checksum, created_at"


def insert(conn, name, checksum, rows, actor_id):
    created = conn.execute(
        f"""INSERT INTO datasets(id,name,checksum,rows,original_rows,row_count,created_by,active_checksum)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(name) DO NOTHING RETURNING {SUMMARY}""",
        (uuid4(), name, checksum, Jsonb(rows), Jsonb(rows), len(rows), actor_id, checksum),
    ).fetchone()
    if created:
        return created, True
    return conn.execute(f"SELECT {SUMMARY} FROM datasets WHERE name=%s", (name,)).fetchone(), False


def retrieve(conn, dataset_id, lock=False):
    statement = "SELECT * FROM datasets WHERE id=%s FOR UPDATE" if lock else "SELECT * FROM datasets WHERE id=%s"
    return conn.execute(statement, (dataset_id,)).fetchone()


def latest(conn, limit, offset):
    return conn.execute(
        f"SELECT {SUMMARY} FROM datasets ORDER BY created_at DESC, id DESC LIMIT %s OFFSET %s",
        (limit, offset),
    ).fetchall()


def apply_withdrawal(conn, dataset_id, withdrawn_ids, active_rows, active_checksum):
    """Advance a batch to its next revision. Caller must hold the row lock."""
    return conn.execute(
        """UPDATE datasets
        SET withdrawn_ids=%s, rows=%s, row_count=%s, revision=revision+1, active_checksum=%s
        WHERE id=%s RETURNING id, name, checksum, row_count, revision, active_checksum, created_at""",
        (Jsonb(withdrawn_ids), Jsonb(active_rows), len(active_rows), active_checksum, dataset_id),
    ).fetchone()
