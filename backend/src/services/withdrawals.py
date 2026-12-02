"""Card withdrawal workflow.

A confirmed withdrawal freezes the batch at a new revision, suspends every
previous handoff for the affected profiles/cards and records an immutable
withdrawal ledger entry. Retrying the same withdrawal (same idempotency key or
the same effective card set) never creates an additional revision.
"""
import hashlib
import json

from src.database import pool
from src.domain.contract import MIN_ROWS
from src.errors import Problem
from src.models import audit, datasets, runs, withdrawals


def _checksum(rows):
    return hashlib.sha256(
        json.dumps(rows, sort_keys=True, separators=(",", ":"), allow_nan=False).encode(),
    ).hexdigest()


def _fingerprint(card_ids):
    # Canonical identity of an effective withdrawal: sorted unique card IDs.
    packed = "\n".join(sorted(set(card_ids)))
    return hashlib.sha256(packed.encode()).hexdigest()


def withdraw(data, actor_id, key):
    if key is None:
        raise Problem(400, "idempotency_key_required",
                      "Withdrawals require an Idempotency-Key so retries cannot create extra revisions.")
    requested = sorted(set(data.card_ids))
    if not requested:
        raise Problem(422, "empty_withdrawal", "Name at least one patrol card to withdraw.")
    if len(requested) != len(data.card_ids):
        raise Problem(422, "duplicate_card_ids", "Withdrawn card IDs must not repeat within one request.")

    with pool.connection() as conn:
        # Same request retried: return the original withdrawal, no new revision.
        existing = withdrawals.by_request_key(conn, actor_id, key)
        if existing is not None:
            if existing["card_fingerprint"] != _fingerprint(requested):
                raise Problem(409, "request_key_conflict",
                              "That Idempotency-Key already identifies a different withdrawal.")
            return existing, False

        dataset = datasets.retrieve(conn, data.dataset_id, lock=True)
        if dataset is None:
            raise Problem(404, "dataset_missing", "Observation batch was not found.")

        active_ids = [row["id"] for row in dataset["rows"]]
        known_ids = set(active_ids) | set(dataset["withdrawn_ids"])
        unknown = sorted(set(requested) - known_ids)
        if unknown:
            raise Problem(422, "unknown_cards",
                          "These cards are not part of this batch: " + ", ".join(unknown[:10]))

        new_ids = sorted(set(requested) - set(dataset["withdrawn_ids"]))
        if not new_ids:
            # Same effective withdrawal retried without a key reuse: return the
            # ledger entry instead of minting another revision.
            duplicate = withdrawals.by_fingerprint(conn, data.dataset_id, _fingerprint(dataset["withdrawn_ids"]))
            if duplicate is not None:
                return duplicate, False
            raise Problem(409, "withdrawal_already_applied",
                          "All named cards were withdrawn by an earlier revision; no new revision was created.")

        cumulative = sorted(set(dataset["withdrawn_ids"]) | set(new_ids))
        active_rows = [row for row in dataset["rows"] if row["id"] not in set(new_ids)]
        if len(active_rows) < MIN_ROWS:
            raise Problem(422, "insufficient_rows",
                          f"After this withdrawal only {len(active_rows)} cards remain; "
                          f"this project requires at least {MIN_ROWS}.")

        # Idempotency on effective content: identical cumulative card sets never
        # produce a second revision even with a fresh Idempotency-Key.
        fingerprint = _fingerprint(cumulative)
        same_content = withdrawals.by_fingerprint(conn, data.dataset_id, fingerprint)
        if same_content is not None:
            return same_content, False

        active_checksum = _checksum(active_rows)
        updated = datasets.apply_withdrawal(conn, data.dataset_id, cumulative, active_rows, active_checksum)
        entry = withdrawals.insert(
            conn, dataset_id=data.dataset_id, revision=updated["revision"],
            withdrawn_ids=cumulative, added_ids=new_ids, remaining_count=len(active_rows),
            checksum=active_checksum, fingerprint=fingerprint, request_key=key, actor_id=actor_id,
        )
        # Stop old profiles and cards from driving handoffs. Late results from
        # calculations already in flight are rejected at completion time too.
        runs.supersede(conn, data.dataset_id,
                       f"Superseded by withdrawal revision {updated['revision']}.")
        audit.record(
            conn, actor_id, "withdrawal.confirmed", data.dataset_id,
            {"withdrawal_id": str(entry["id"]), "revision": updated["revision"],
             "added_card_ids": new_ids, "withdrawn_card_ids": cumulative,
             "remaining_row_count": len(active_rows), "active_checksum": active_checksum},
        )
        return entry, True


def detail(withdrawal_id):
    with pool.connection() as conn:
        entry = withdrawals.retrieve(conn, withdrawal_id)
    if entry is None:
        raise Problem(404, "withdrawal_missing", "Withdrawal was not found.")
    return entry


def list_for_dataset(dataset_id, limit, offset):
    with pool.connection() as conn:
        if datasets.retrieve(conn, dataset_id) is None:
            raise Problem(404, "dataset_missing", "Observation batch was not found.")
        return withdrawals.for_dataset(conn, dataset_id, limit, offset)
