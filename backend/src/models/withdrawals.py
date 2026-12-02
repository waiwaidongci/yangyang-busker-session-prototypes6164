from uuid import uuid4

from psycopg.types.json import Jsonb


SUMMARY = (
    "id, dataset_id, revision, withdrawn_card_ids, added_card_ids, remaining_row_count, "
    "checksum, card_fingerprint, request_key, created_at"
)


def insert(conn, *, dataset_id, revision, withdrawn_ids, added_ids, remaining_count,
           checksum, fingerprint, request_key, actor_id):
    return conn.execute(
        f"""INSERT INTO withdrawals(
            id, dataset_id, revision, withdrawn_card_ids, added_card_ids, remaining_row_count,
            checksum, card_fingerprint, request_key, created_by
        ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING {SUMMARY}""",
        (uuid4(), dataset_id, revision, Jsonb(withdrawn_ids), Jsonb(added_ids), remaining_count,
         checksum, fingerprint, request_key, actor_id),
    ).fetchone()


def by_fingerprint(conn, dataset_id, fingerprint):
    return conn.execute(
        f"SELECT {SUMMARY} FROM withdrawals WHERE dataset_id=%s AND card_fingerprint=%s",
        (dataset_id, fingerprint),
    ).fetchone()


def by_request_key(conn, actor_id, request_key):
    if request_key is None:
        return None
    return conn.execute(
        f"SELECT {SUMMARY} FROM withdrawals WHERE created_by=%s AND request_key=%s",
        (actor_id, request_key),
    ).fetchone()


def retrieve(conn, withdrawal_id):
    return conn.execute(f"SELECT {SUMMARY} FROM withdrawals WHERE id=%s", (withdrawal_id,)).fetchone()


def for_dataset(conn, dataset_id, limit, offset):
    return conn.execute(
        f"SELECT {SUMMARY} FROM withdrawals WHERE dataset_id=%s "
        f"ORDER BY revision DESC, id DESC LIMIT %s OFFSET %s",
        (dataset_id, limit, offset),
    ).fetchall()
