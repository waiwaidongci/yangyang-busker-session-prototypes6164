"""Additional edge cases for revisions, guards and access control."""
from .conftest import demo_dataset_id, drain_queue, submit_run, wait_run


def _h(token):
    return {"Authorization": f"Bearer {token}"}


def test_cumulative_withdrawals_advance_revisions_and_refit_chain(auth):
    client, tokens = auth
    analyst, reviewer = tokens.analyst, tokens.reviewer
    dataset_id = demo_dataset_id(client, analyst)

    run0 = submit_run(client, analyst, dataset_id, "chain-run-0")
    drain_queue()
    client.put(
        f"/api/runs/{run0}/review",
        json={"verdict": "approve", "note": "Approving the original three profiles."},
        headers=_h(reviewer),
    )

    detail0 = wait_run(client, analyst, run0)
    from src.domain.algorithm import holdout_ids_for
    holdout = set(holdout_ids_for(detail0["report"]["artifact"]["records"]))
    fitting = [r["id"] for r in detail0["report"]["artifact"]["records"] if r["id"] not in holdout]

    # Revision 1
    w1 = client.post(
        "/api/withdrawals",
        json={"dataset_id": dataset_id, "card_ids": fitting[:2]},
        headers={**_h(analyst), "Idempotency-Key": "chain-w1"},
    )
    assert w1.status_code == 201 and w1.json()["revision"] == 1
    run1 = submit_run(client, analyst, dataset_id, "chain-run-1")
    drain_queue()
    assert client.get(f"/api/runs/{run1}/release", headers=_h(analyst)).status_code == 200

    # Revision 2 withdraws further training cards; the chain inherits the
    # original revision-zero human approval all the way through.
    w2 = client.post(
        "/api/withdrawals",
        json={"dataset_id": dataset_id, "card_ids": fitting[2:5]},
        headers={**_h(analyst), "Idempotency-Key": "chain-w2"},
    )
    assert w2.status_code == 201
    body2 = w2.json()
    assert body2["revision"] == 2
    assert body2["added_card_ids"] == sorted(fitting[2:5])
    assert set(body2["withdrawn_card_ids"]) == set(fitting[:5])
    assert body2["remaining_row_count"] == 175

    run2 = submit_run(client, analyst, dataset_id, "chain-run-2")
    drain_queue()
    detail2 = wait_run(client, analyst, run2)
    assert detail2["input_revision"] == 2
    assert detail2["report"]["diagnostics"]["fitting_rows"] == 139
    carried = client.get(f"/api/runs/{run2}/release", headers=_h(analyst))
    assert carried.status_code == 200
    basis = carried.json()["approval_basis"]
    assert basis["basis_type"] == "carried_approval"
    assert basis["basis_run_id"] == run0
    assert basis["basis_revision"] == 0

    # The revision-1 run is now suspended as well.
    suspended = client.get(f"/api/runs/{run1}/release", headers=_h(analyst))
    assert suspended.status_code == 409
    assert suspended.json()["code"] == "handoff_suspended"


def test_withdrawal_below_minimum_rows_is_rejected_without_changing_state(auth):
    client, tokens = auth
    analyst = tokens.analyst
    dataset_id = demo_dataset_id(client, analyst)
    before = client.get(
        f"/api/public-performance-session-categories/{dataset_id}", headers=_h(analyst),
    ).json()

    # 180 rows, minimum is 35: attempt to withdraw 150 at once.
    ids = [f"xd-session-{i:03d}" for i in range(1, 151)]
    response = client.post(
        "/api/withdrawals",
        json={"dataset_id": dataset_id, "card_ids": ids},
        headers={**_h(analyst), "Idempotency-Key": "too-many"},
    )
    assert response.status_code == 422
    assert response.json()["code"] == "insufficient_rows"

    after = client.get(
        f"/api/public-performance-session-categories/{dataset_id}", headers=_h(analyst),
    ).json()
    assert after["revision"] == before["revision"] == 0
    assert after["row_count"] == before["row_count"] == 180
    assert client.get(
        "/api/withdrawals" + f"?dataset_id={dataset_id}", headers=_h(tokens.reviewer),
    ).json() == []


def test_withdrawal_requires_analyst_role_and_ledger_requires_reviewer(auth):
    client, tokens = auth
    dataset_id = demo_dataset_id(client, tokens.analyst)
    payload = {"dataset_id": dataset_id, "card_ids": ["xd-session-003"]}

    for token in (tokens.reader, tokens.reviewer):
        denied = client.post(
            "/api/withdrawals", json=payload,
            headers={**_h(token), "Idempotency-Key": f"role-{token[:6]}"},
        )
        assert denied.status_code == 403

    # Unidentified callers are rejected outright.
    assert client.post(
        "/api/withdrawals", json=payload, headers={"Idempotency-Key": "no-auth"},
    ).status_code == 401

    for token in (tokens.analyst, tokens.reader):
        assert client.get("/api/handoff-events", headers=_h(token)).status_code == 403


def test_reviewer_can_read_withdrawal_ledger_entry(auth):
    client, tokens = auth
    analyst, reviewer = tokens.analyst, tokens.reviewer
    dataset_id = demo_dataset_id(client, analyst)
    created = client.post(
        "/api/withdrawals",
        json={"dataset_id": dataset_id, "card_ids": ["xd-session-004"]},
        headers={**_h(analyst), "Idempotency-Key": "ledger-entry"},
    )
    withdrawal_id = created.json()["id"]
    fetched = client.get(f"/api/withdrawals/{withdrawal_id}", headers=_h(reviewer))
    assert fetched.status_code == 200
    assert fetched.json()["id"] == withdrawal_id
    assert fetched.json()["revision"] == 1

    assert client.get(f"/api/withdrawals/{withdrawal_id}", headers=_h(analyst)).status_code == 403


def test_mixed_known_and_unknown_cards_are_rejected_atomically(auth):
    client, tokens = auth
    analyst = tokens.analyst
    dataset_id = demo_dataset_id(client, analyst)
    response = client.post(
        "/api/withdrawals",
        json={"dataset_id": dataset_id, "card_ids": ["xd-session-005", "ghost"]},
        headers={**_h(analyst), "Idempotency-Key": "mixed"},
    )
    assert response.status_code == 422
    assert response.json()["code"] == "unknown_cards"
    detail = client.get(
        f"/api/public-performance-session-categories/{dataset_id}", headers=_h(analyst),
    ).json()
    assert detail["revision"] == 0


def test_capacity_zero_handoff_is_journaled_with_empty_items(auth):
    client, tokens = auth
    analyst, reviewer = tokens.analyst, tokens.reviewer
    dataset_id = demo_dataset_id(client, analyst)
    run_id = submit_run(client, analyst, dataset_id, "cap-zero")
    drain_queue()
    client.put(
        f"/api/runs/{run_id}/review",
        json={"verdict": "approve", "note": "Approving capacity-zero journaling check."},
        headers=_h(reviewer),
    )
    empty = client.get(
        f"/api/runs/{run_id}/release/busker-observation-rounds?capacity=0", headers=_h(analyst),
    )
    assert empty.status_code == 200
    assert empty.json()["items"] == []

    events = client.get(f"/api/handoff-events?run_id={run_id}", headers=_h(reviewer)).json()
    logged = next(e for e in events if e["event_type"] == "observation_rounds")
    assert logged["capacity"] == 0
    assert logged["item_count"] == 0
    assert logged["basis_type"] == "reviewer_approval"
