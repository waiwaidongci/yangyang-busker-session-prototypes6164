"""End-to-end withdrawal, suspension and revalidation workflow tests."""
from src.database import pool
from src.models import runs as run_model
from src.models import datasets
from src.services import compute

from .conftest import demo_dataset_id, drain_queue, submit_run, wait_run


def _h(token):
    return {"Authorization": f"Bearer {token}"}


def test_full_withdrawal_carries_approval_and_journals_handoffs(auth):
    client, tokens = auth
    analyst, reviewer = tokens.analyst, tokens.reviewer
    dataset_id = demo_dataset_id(client, analyst)

    # Baseline run at revision 0, approved by the reviewer.
    run0 = submit_run(client, analyst, dataset_id, "key-run-0")
    assert drain_queue() == 1
    detail0 = wait_run(client, analyst, run0)
    assert detail0["state"] == "succeeded"
    assert detail0["input_revision"] == 0
    metric0 = detail0["report"]["metrics"]["holdout_mean_mismatch_share"]
    assert metric0 <= 0.22
    baseline_prototypes = detail0["report"]["diagnostics"]["prototypes"]

    review = client.put(
        f"/api/runs/{run0}/review",
        json={"verdict": "approve", "note": "Gate passed; approve the baseline handoff."},
        headers=_h(reviewer),
    )
    assert review.status_code == 200

    # The original release works and is journaled.
    release = client.get(f"/api/runs/{run0}/release", headers=_h(analyst))
    assert release.status_code == 200
    assert release.json()["approval_basis"]["basis_type"] == "reviewer_approval"

    # Withdraw two fitting cards (no holdout card), preserving the evidence.
    records = detail0["report"]["artifact"]["records"]
    # Revision-zero diagnostics do not store holdout ids; derive them directly.
    from src.domain.algorithm import holdout_ids_for
    holdout_set = set(holdout_ids_for(records))
    fitting_ids = [row["id"] for row in records if row["id"] not in holdout_set][:2]

    withdrawal = client.post(
        "/api/withdrawals",
        json={"dataset_id": dataset_id, "card_ids": fitting_ids},
        headers={**_h(analyst), "Idempotency-Key": "withdraw-1"},
    )
    assert withdrawal.status_code == 201, withdrawal.text
    entry = withdrawal.json()
    assert entry["revision"] == 1
    assert entry["added_card_ids"] == sorted(fitting_ids)
    assert entry["withdrawn_card_ids"] == sorted(fitting_ids)
    assert entry["remaining_row_count"] == 178

    # Old run is suspended: release, csv and capacity plan all refuse.
    assert client.get(f"/api/runs/{run0}/release", headers=_h(analyst)).status_code == 409
    assert client.get(f"/api/runs/{run0}/release.csv", headers=_h(analyst)).status_code == 409
    plan = client.get(
        f"/api/runs/{run0}/release/busker-observation-rounds?capacity=5", headers=_h(analyst),
    )
    assert plan.status_code == 409
    # A reviewer cannot sign the suspended run either.
    blocked = client.put(
        f"/api/runs/{run0}/review",
        json={"verdict": "reject", "note": "Trying to sign an old suspended run."},
        headers=_h(reviewer),
    )
    assert blocked.status_code == 409

    # Refit on the remaining training cards; the original holdout stays eval-only.
    run1 = submit_run(client, analyst, dataset_id, "key-run-1")
    assert drain_queue() == 1
    detail1 = wait_run(client, analyst, run1)
    assert detail1["state"] == "succeeded"
    assert detail1["input_revision"] == 1
    diag1 = detail1["report"]["diagnostics"]
    assert diag1["fitting_rows"] == 142  # 144 original fitting cards minus 2 withdrawn
    assert diag1["holdout_rows"] == 36  # original holdout count, unchanged
    assert set(fitting_ids).isdisjoint(diag1["remaining_holdout_ids"])
    assert detail1["report"]["observations"] == 178
    # Same prototypes, same per-holdout-card mismatch counts, gate still passes.
    assert diag1["prototypes"] == baseline_prototypes
    baseline_holdout_mismatch = {
        row["id"]: row["mismatch_count"] for row in records if row["id"] in holdout_set
    }
    refit_holdout_mismatch = {
        row["id"]: row["mismatch_count"]
        for row in detail1["report"]["artifact"]["records"]
        if row["id"] in holdout_set
    }
    assert refit_holdout_mismatch == baseline_holdout_mismatch
    assert detail1["report"]["metrics"]["holdout_mean_mismatch_share"] <= 0.22

    # No review on the refit, yet release is restored on the carried approval.
    carried = client.get(f"/api/runs/{run1}/release", headers=_h(analyst))
    assert carried.status_code == 200, carried.text
    body = carried.json()
    assert body["approval_basis"]["basis_type"] == "carried_approval"
    assert body["approval_basis"]["basis_run_id"] == run0
    assert body["approval_basis"]["basis_revision"] == 0
    assert body["approval_basis"]["basis_reviewer"] == "reviewer"
    assert body["revalidation"]["eligible"] is True
    assert body["revalidation"]["same_prototypes"] is True
    assert body["revalidation"]["same_holdout_mismatches"] is True
    assert body["revalidation"]["gate_passes"] is True
    assert body["input_revision"] == 1

    rounds = client.get(
        f"/api/runs/{run1}/release/busker-observation-rounds?capacity=5", headers=_h(tokens.reader),
    )
    assert rounds.status_code == 200
    assert rounds.json()["capacity"] == 5

    # Read back every handoff with its batch and approval basis.
    events = client.get(
        f"/api/handoff-events?run_id={run1}", headers=_h(reviewer),
    )
    assert events.status_code == 200
    event_types = {item["event_type"] for item in events.json()}
    assert event_types == {"release_manifest", "observation_rounds"}
    for item in events.json():
        assert item["input_revision"] == 1
        assert item["basis_type"] == "carried_approval"
        assert item["basis_run_id"] == run0
        assert item["active_checksum"] == body["active_checksum"]
        assert item["dataset_sha256"] == body["dataset_sha256"]

    all_events = client.get(
        f"/api/handoff-events?dataset_id={dataset_id}", headers=_h(reviewer),
    )
    assert all_events.status_code == 200
    # One baseline manifest (reviewer_approval) plus the two carried events.
    assert len(all_events.json()) == 3
    assert any(item["basis_type"] == "reviewer_approval" for item in all_events.json())

    # A reader cannot read the ledger; analyst cannot withdraw without a key header.
    assert client.get("/api/handoff-events", headers=_h(analyst)).status_code == 403
    missing_key = client.post(
        "/api/withdrawals",
        json={"dataset_id": dataset_id, "card_ids": [fitting_ids[0]]},
        headers=_h(analyst),
    )
    assert missing_key.status_code == 422


def test_withdrawal_retry_does_not_create_a_second_revision(auth):
    client, tokens = auth
    analyst = tokens.analyst
    dataset_id = demo_dataset_id(client, analyst)
    records = client.get(
        f"/api/public-performance-session-categories/{dataset_id}", headers=_h(analyst),
    ).json()
    target = records["preview"][0]["id"]
    payload = {"dataset_id": dataset_id, "card_ids": [target]}

    first = client.post(
        "/api/withdrawals", json=payload,
        headers={**_h(analyst), "Idempotency-Key": "retry-key"},
    )
    assert first.status_code == 201
    assert first.json()["revision"] == 1

    # Exact retry with the same key returns the same revision.
    retry = client.post(
        "/api/withdrawals", json=payload,
        headers={**_h(analyst), "Idempotency-Key": "retry-key"},
    )
    assert retry.status_code == 201
    assert retry.json()["id"] == first.json()["id"]

    # Same effective withdrawal with a different key still adds no revision.
    other_key = client.post(
        "/api/withdrawals", json=payload,
        headers={**_h(analyst), "Idempotency-Key": "different-key"},
    )
    assert other_key.json()["id"] == first.json()["id"]

    detail = client.get(
        f"/api/public-performance-session-categories/{dataset_id}", headers=_h(analyst),
    )
    assert detail.json()["revision"] == 1

    # A conflicting idempotency key is rejected rather than reused.
    conflict = client.post(
        "/api/withdrawals",
        json={"dataset_id": dataset_id, "card_ids": [records["preview"][1]["id"]]},
        headers={**_h(analyst), "Idempotency-Key": "retry-key"},
    )
    assert conflict.status_code == 409

    listed = client.get(
        f"/api/withdrawals?dataset_id={dataset_id}", headers=_h(tokens.reviewer),
    )
    assert listed.status_code == 200
    assert len(listed.json()) == 1


def test_queued_run_is_failed_by_a_withdrawal(auth):
    client, tokens = auth
    analyst = tokens.analyst
    dataset_id = demo_dataset_id(client, analyst)
    queued_run = submit_run(client, analyst, dataset_id, "queued-before-withdraw")

    target = client.get(
        f"/api/public-performance-session-categories/{dataset_id}", headers=_h(analyst),
    ).json()["preview"][0]["id"]
    withdrawn = client.post(
        "/api/withdrawals",
        json={"dataset_id": dataset_id, "card_ids": [target]},
        headers={**_h(analyst), "Idempotency-Key": "w-queued"},
    )
    assert withdrawn.status_code == 201

    # The queued job was failed synchronously by the withdrawal; the worker
    # finds nothing left to process.
    assert drain_queue() == 0
    detail = wait_run(client, analyst, queued_run)
    assert detail["state"] == "failed"
    assert detail["superseded_at"] is not None
    assert "withdrawal" in detail["failure"]


def test_late_result_after_concurrent_withdrawal_is_discarded(auth, monkeypatch):
    client, tokens = auth
    analyst = tokens.analyst
    dataset_id = demo_dataset_id(client, analyst)
    run_id = submit_run(client, analyst, dataset_id, "concurrent-run")

    # Claim the job as the worker would, then confirm a withdrawal while the
    # calculation is conceptually still running.
    with pool.connection() as conn:
        job = run_model.claim(conn)
    assert str(job["id"]) == run_id
    assert job["state"] == "running"

    with pool.connection() as conn:
        dataset = datasets.retrieve(conn, job["dataset_id"])
        target = dataset["rows"][0]["id"]
    client.post(
        "/api/withdrawals",
        json={"dataset_id": dataset_id, "card_ids": [target]},
        headers={**_h(analyst), "Idempotency-Key": "concurrent-withdraw"},
    )

    # The calculation finishes now; the completion guard must reject it.
    compute._complete(job, dataset)
    detail = wait_run(client, analyst, run_id)
    assert detail["state"] == "failed"
    assert detail["report"] is None
    assert "late result" in detail["failure"]

    # No release is possible through the discarded run, even after another refit.
    assert client.get(f"/api/runs/{run_id}/release", headers=_h(analyst)).status_code == 409


def test_run_claimed_before_withdrawal_fails_on_retry_guard(auth):
    client, tokens = auth
    analyst = tokens.analyst
    dataset_id = demo_dataset_id(client, analyst)
    run_id = submit_run(client, analyst, dataset_id, "lease-run")

    with pool.connection() as conn:
        job = run_model.claim(conn)
    assert str(job["id"]) == run_id

    with pool.connection() as conn:
        dataset = datasets.retrieve(conn, dataset_id)
        target = dataset["rows"][0]["id"]
    client.post(
        "/api/withdrawals",
        json={"dataset_id": dataset_id, "card_ids": [target]},
        headers={**_h(analyst), "Idempotency-Key": "lease-withdraw"},
    )

    # Simulate the worker dying: expire the lease while the job is still running.
    with pool.connection() as conn:
        conn.execute(
            "UPDATE runs SET lease_until=now()-interval '1 minute' WHERE id=%s", (run_id,),
        )

    # Re-claim and let the start-of-job revision guard reject the stale input.
    assert drain_queue() == 1
    detail = wait_run(client, analyst, run_id)
    assert detail["state"] == "failed"
    assert detail["report"] is None
    assert "newer revision" in detail["failure"]


def test_withdrawing_a_holdout_card_keeps_survivors_evaluation_only(auth):
    client, tokens = auth
    analyst, reviewer = tokens.analyst, tokens.reviewer
    dataset_id = demo_dataset_id(client, analyst)
    run0 = submit_run(client, analyst, dataset_id, "holdout-base")
    drain_queue()
    detail0 = wait_run(client, analyst, run0)
    client.put(
        f"/api/runs/{run0}/review",
        json={"verdict": "approve", "note": "Baseline approval before holdout withdrawal."},
        headers=_h(reviewer),
    )

    from src.domain.algorithm import holdout_ids_for
    holdout_id = holdout_ids_for(detail0["report"]["artifact"]["records"])[0]

    response = client.post(
        "/api/withdrawals",
        json={"dataset_id": dataset_id, "card_ids": [holdout_id]},
        headers={**_h(analyst), "Idempotency-Key": "holdout-withdraw"},
    )
    assert response.status_code == 201
    run1 = submit_run(client, analyst, dataset_id, "holdout-refit")
    drain_queue()
    detail1 = wait_run(client, analyst, run1)
    diag = detail1["report"]["diagnostics"]
    assert holdout_id in diag["withdrawn_holdout_ids"]
    assert holdout_id not in diag["remaining_holdout_ids"]
    assert diag["holdout_rows"] == 35
    assert diag["fitting_rows"] == 144  # untouched training cards

    # Surviving holdout evidence is unchanged; approval can still carry over.
    carried = client.get(f"/api/runs/{run1}/release", headers=_h(analyst))
    assert carried.status_code == 200
    assert carried.json()["approval_basis"]["basis_type"] == "carried_approval"
    assert carried.json()["revalidation"]["surviving_holdout_cards"] == diag["remaining_holdout_ids"]


def test_changed_evidence_requires_reviewer_resigning(auth):
    client, tokens = auth
    analyst, reviewer = tokens.analyst, tokens.reviewer
    dataset_id = demo_dataset_id(client, analyst)
    run0 = submit_run(client, analyst, dataset_id, "base-3", parameters={"pattern_count": 3})
    drain_queue()
    client.put(
        f"/api/runs/{run0}/review",
        json={"verdict": "approve", "note": "Three-pattern baseline is approved."},
        headers=_h(reviewer),
    )

    # Withdraw enough holdout-adjacent cards to perturb the refit evidence,
    # then fit a different pattern count so prototypes necessarily change.
    detail0 = wait_run(client, analyst, run0)
    all_ids = [row["id"] for row in detail0["report"]["artifact"]["records"]]
    withdrawn = all_ids[10:15]
    client.post(
        "/api/withdrawals",
        json={"dataset_id": dataset_id, "card_ids": withdrawn},
        headers={**_h(analyst), "Idempotency-Key": "evidence-change"},
    )
    run1 = submit_run(client, analyst, dataset_id, "refit-2", parameters={"pattern_count": 2})
    drain_queue()
    detail1 = wait_run(client, analyst, run1)
    assert detail1["state"] == "succeeded"

    refused = client.get(f"/api/runs/{run1}/release", headers=_h(analyst))
    assert refused.status_code == 409
    assert refused.json()["code"] == "revalidation_failed"

    # A fresh human review restores the handoff once the reviewer re-signs.
    if detail1["report"]["handoff"]["eligible"]:
        review = client.put(
            f"/api/runs/{run1}/review",
            json={"verdict": "approve", "note": "Re-signing after revalidation changed the prototypes."},
            headers=_h(reviewer),
        )
        assert review.status_code == 200
        release = client.get(f"/api/runs/{run1}/release", headers=_h(analyst))
        assert release.status_code == 200
        assert release.json()["approval_basis"]["basis_type"] == "reviewer_approval"
    else:
        review = client.put(
            f"/api/runs/{run1}/review",
            json={"verdict": "reject", "note": "Gate failed after the evidence changed."},
            headers=_h(reviewer),
        )
        assert review.status_code == 200
        assert client.get(f"/api/runs/{run1}/release", headers=_h(analyst)).status_code == 409


def test_withdrawal_validation(auth):
    client, tokens = auth
    analyst = tokens.analyst
    dataset_id = demo_dataset_id(client, analyst)

    unknown = client.post(
        "/api/withdrawals",
        json={"dataset_id": dataset_id, "card_ids": ["no-such-card"]},
        headers={**_h(analyst), "Idempotency-Key": "bad-card"},
    )
    assert unknown.status_code == 422
    assert unknown.json()["code"] == "unknown_cards"

    duplicate = client.post(
        "/api/withdrawals",
        json={"dataset_id": dataset_id, "card_ids": ["xd-session-001", "xd-session-001"]},
        headers={**_h(analyst), "Idempotency-Key": "dup-card"},
    )
    assert duplicate.status_code == 422
    assert duplicate.json()["code"] == "duplicate_card_ids"

    # Reader role cannot withdraw.
    forbidden = client.post(
        "/api/withdrawals",
        json={"dataset_id": dataset_id, "card_ids": ["xd-session-002"]},
        headers={**_h(tokens.reader), "Idempotency-Key": "reader-withdraw"},
    )
    assert forbidden.status_code == 403

    missing_batch = client.post(
        "/api/withdrawals",
        json={"dataset_id": "00000000-0000-0000-0000-000000000000", "card_ids": ["x"]},
        headers={**_h(analyst), "Idempotency-Key": "missing-batch"},
    )
    assert missing_batch.status_code == 404
