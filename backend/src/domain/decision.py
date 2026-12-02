"""Handoff criterion for 街头演出公用场位驻足观察排程."""


RULE = {"metric": 'holdout_mean_mismatch_share', "operator": '<=', "threshold": 0.22,
        "success_action": 'release_public_performance_observations', "fallback_action": 'collect_session_category_examples'}


def handoff(result):
    value = result["metrics"][RULE["metric"]]
    eligible = value <= RULE["threshold"]
    return {
        **RULE, "observed": value, "eligible": eligible,
        "action": RULE["success_action"] if eligible else RULE["fallback_action"],
        "review_ids": [row["id"] for row in result["records"] if row["review"]],
    }
