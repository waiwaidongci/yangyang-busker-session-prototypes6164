"""Domain-level checks for revision fitting and approval revalidation."""
import copy

import pytest

from src.domain import algorithm
from src.domain.contract import Parameters
from src.domain.fixture import sample_rows
from src.domain.revalidation import revalidate


FIELDS = algorithm.FIELDS
PARAMS = Parameters(pattern_count=3)


def _run(rows):
    return algorithm.evaluate(rows, PARAMS)


def _revised(original, withdrawn_ids):
    return algorithm.evaluate_revision(original, withdrawn_ids, PARAMS)


def test_holdout_roles_are_stable_across_withdrawals():
    rows = sample_rows()
    baseline = _run(rows)
    baseline_holdout = set(algorithm.holdout_ids_for(baseline["records"]))
    assert len(baseline_holdout) == 36

    # Withdraw three training cards: every surviving card keeps its role.
    fitting_ids = [row["id"] for row in rows if row["id"] not in baseline_holdout][:3]
    revised = _revised(rows, fitting_ids)
    assert set(revised["diagnostics"]["remaining_holdout_ids"]) == baseline_holdout
    assert revised["diagnostics"]["fitting_rows"] == 141
    assert revised["diagnostics"]["holdout_rows"] == 36
    assert revised["diagnostics"]["withdrawn_rows"] == 3


def test_withdrawing_holdout_cards_never_promotes_them_to_fitting():
    rows = sample_rows()
    baseline_holdout = algorithm.holdout_ids_for(_run(rows)["records"])
    removed = baseline_holdout[:4]
    revised = _revised(rows, removed)
    assert set(removed).isdisjoint(revised["diagnostics"]["remaining_holdout_ids"])
    assert revised["diagnostics"]["withdrawn_holdout_ids"] == sorted(removed)
    # No replacement card is promoted into the holdout split.
    assert revised["diagnostics"]["holdout_rows"] == 32
    assert revised["diagnostics"]["fitting_rows"] == 144


def test_revision_refit_matches_baseline_evidence_for_training_withdrawal():
    rows = sample_rows()
    baseline = _run(rows)
    fitting_ids = [
        row["id"] for row in baseline["records"]
        if row["id"] not in set(algorithm.holdout_ids_for(baseline["records"]))
    ][:5]
    revised = _revised(rows, fitting_ids)
    assert algorithm.prototype_signature(revised) == algorithm.prototype_signature(baseline)
    baseline_map = algorithm.holdout_mismatch_by_id(
        baseline, fallback_holdout_ids=algorithm.holdout_ids_for(baseline["records"])
    )
    revised_map = algorithm.holdout_mismatch_by_id(revised)
    assert revised_map == baseline_map


def test_unknown_withdrawn_card_is_rejected():
    rows = sample_rows()
    with pytest.raises(ValueError, match="not part of this batch"):
        algorithm.evaluate_revision(rows, ["ghost-card"], PARAMS)


def test_withdrawing_every_holdout_card_is_rejected():
    rows = sample_rows()
    holdout = algorithm.holdout_ids_for(_run(rows)["records"])
    with pytest.raises(ValueError, match="holdout"):
        algorithm.evaluate_revision(rows, holdout, PARAMS)


def _baseline_run_row(rows):
    result = _run(rows)
    return {
        "id": "11111111-1111-1111-1111-111111111111",
        "input_revision": 0,
        "report": {
            **result,
            "artifact": {"columns": list(result["records"][0]), "records": result["records"]},
        },
    }


def test_revalidation_passes_only_when_all_three_conditions_hold():
    rows = sample_rows()
    baseline = _baseline_run_row(rows)
    fitting_ids = [
        row["id"] for row in rows
        if row["id"] not in set(algorithm.holdout_ids_for(baseline["report"]["artifact"]["records"]))
    ][:2]
    unchanged = _revised(rows, fitting_ids)
    verdict = revalidate(unchanged, baseline)
    assert verdict["eligible"] is True
    assert verdict["same_prototypes"] is True
    assert verdict["same_holdout_mismatches"] is True
    assert verdict["gate_passes"] is True

    # Different profile combinations block carry-over.
    perturbed = copy.deepcopy(unchanged)
    perturbed["diagnostics"]["prototypes"][0]["site_class"] = "rehearsal-site"
    verdict = revalidate(perturbed, baseline)
    assert verdict["eligible"] is False
    assert verdict["same_prototypes"] is False

    # A changed per-card holdout mismatch blocks carry-over.
    perturbed = copy.deepcopy(unchanged)
    target_id = perturbed["diagnostics"]["remaining_holdout_ids"][0]
    for record in perturbed["records"]:
        if record["id"] == target_id:
            record["mismatch_count"] += 1
    verdict = revalidate(perturbed, baseline)
    assert verdict["eligible"] is False
    assert verdict["same_holdout_mismatches"] is False
    assert verdict["changed_mismatch_cards"] == [target_id]

    # A holdout card the baseline never saw blocks carry-over.
    perturbed = copy.deepcopy(unchanged)
    perturbed["diagnostics"]["remaining_holdout_ids"].append("newcomer-card")
    perturbed["records"].append({**perturbed["records"][0], "id": "newcomer-card", "mismatch_count": 1})
    verdict = revalidate(perturbed, baseline)
    assert verdict["same_holdout_mismatches"] is False
    assert verdict["new_holdout_cards"] == ["newcomer-card"]

    # A failing gate blocks carry-over even with identical evidence.
    perturbed = copy.deepcopy(unchanged)
    perturbed["metrics"]["holdout_mean_mismatch_share"] = 0.9
    verdict = revalidate(perturbed, baseline)
    assert verdict["eligible"] is False
    assert verdict["gate_passes"] is False
