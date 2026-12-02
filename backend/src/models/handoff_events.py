def record(conn, *, run_id, dataset_id, event_type, input_revision, active_checksum, dataset_sha256,
           capacity, item_count, basis_type, basis_run_id, basis_revision, basis_reviewer, actor_id):
    return conn.execute(
        """INSERT INTO handoff_events(
            run_id, dataset_id, event_type, input_revision, active_checksum, dataset_sha256,
            capacity, item_count, basis_type, basis_run_id, basis_revision, basis_reviewer, actor_id
        ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        RETURNING id, run_id, dataset_id, event_type, input_revision, active_checksum, dataset_sha256,
            capacity, item_count, basis_type, basis_run_id, basis_revision, basis_reviewer, created_at""",
        (run_id, dataset_id, event_type, input_revision, active_checksum, dataset_sha256,
         capacity, item_count, basis_type, basis_run_id, basis_revision, basis_reviewer, actor_id),
    ).fetchone()

def list_events(conn, run_id, dataset_id, limit, offset):
    clauses = []
    args = []
    if run_id is not None:
        clauses.append("run_id=%s")
        args.append(run_id)
    if dataset_id is not None:
        clauses.append("dataset_id=%s")
        args.append(dataset_id)
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    return conn.execute(
        f"""SELECT h.id, h.run_id, h.dataset_id, h.event_type, h.input_revision, h.active_checksum,
            h.dataset_sha256, h.capacity, h.item_count, h.basis_type, h.basis_run_id, h.basis_revision,
            h.basis_reviewer, h.created_at, u.username AS actor
        FROM handoff_events h LEFT JOIN users u ON u.id=h.actor_id{where}
        ORDER BY h.id DESC LIMIT %s OFFSET %s""",
        (*args, limit, offset),
    ).fetchall()
