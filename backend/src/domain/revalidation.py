"""Revalidation rules for restoring a handoff after a card withdrawal.

A refit inherits the original reviewer approval without a new signature only
when all of the following hold:

* the profile category combinations are unchanged (same ordered prototypes),
* every surviving original holdout card keeps the same per-card mismatch count,
* the handoff gate (``holdout_mean_mismatch_share <= threshold``) still passes.

Anything else leaves the new run waiting for a fresh reviewer decision.
"""
from src.domain.algorithm import holdout_ids_for, holdout_mismatch_by_id, prototype_signature
from src.domain.decision import RULE


def _unpack(report_or_result):
    """Accept either a stored run report or a raw algorithm result."""
    if "artifact" in report_or_result:
        return {
            **report_or_result,
            "records": report_or_result["artifact"]["records"],
        }
    return report_or_result


def revalidate(latest_report, baseline_run):
    """Compare a post-withdrawal report against the last human-approved run.

    ``baseline_run`` is the runs row carrying the original human review; its
    report holds the algorithm result that was signed off.
    """
    latest = _unpack(latest_report)
    baseline = _unpack(baseline_run["report"])

    latest_prototypes = prototype_signature(latest)
    baseline_prototypes = prototype_signature(baseline)
    same_prototypes = latest_prototypes == baseline_prototypes

    latest_holdout = holdout_mismatch_by_id(latest)
    baseline_diagnostics = baseline["diagnostics"]
    if baseline_diagnostics.get("remaining_holdout_ids"):
        baseline_holdout = holdout_mismatch_by_id(baseline)
    else:
        # Revision-zero reports predate explicit holdout bookkeeping; derive
        # the same every-fifth partition from the original record ordering.
        fallback = holdout_ids_for(baseline["records"])
        baseline_holdout = holdout_mismatch_by_id(baseline, fallback_holdout_ids=fallback)

    # Surviving holdout cards are the intersection: withdrawn holdout cards
    # simply no longer exist and cannot participate in the comparison.
    surviving = sorted(set(latest_holdout) & set(baseline_holdout))
    # A card present in the latest holdout but unknown to the approved baseline
    # cannot claim unchanged evidence, so it blocks automatic carry-over.
    new_cards = sorted(set(latest_holdout) - set(baseline_holdout))
    changed = [
        card_id for card_id in surviving
        if latest_holdout[card_id] != baseline_holdout[card_id]
    ]
    same_holdout_mismatches = not changed and not new_cards
    gate_value = latest["metrics"][RULE["metric"]]
    gate_passes = gate_value <= RULE["threshold"]

    eligible = same_prototypes and same_holdout_mismatches and gate_passes
    return {
        "eligible": eligible,
        "baseline_run_id": str(baseline_run["id"]),
        "baseline_revision": baseline_run["input_revision"],
        "same_prototypes": same_prototypes,
        "same_holdout_mismatches": same_holdout_mismatches,
        "gate_passes": gate_passes,
        "observed_metric": gate_value,
        "threshold": RULE["threshold"],
        "surviving_holdout_cards": surviving,
        "changed_mismatch_cards": changed,
        "new_holdout_cards": new_cards,
    }
