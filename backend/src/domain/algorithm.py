"""Fit categorical operating patterns with coordinate-wise modes and Hamming distance."""
import numpy as np

from src.domain.numeric import number


FIELDS = ("site_class", "period", "duration_band", "audience_band", "turnover_band")
SEED = 51293
RESTARTS = 15


def distances(rows, representatives):
    return np.count_nonzero(rows[:, None, :] != representatives[None, :, :], axis=2)


def start_modes(unique, count, rng):
    best = [unique[rng.integers(len(unique))]]
    while len(best) < count:
        weight = distances(unique, np.array(best)).min(axis=1).astype(float) ** 2
        best.append(unique[rng.choice(len(unique), p=weight / weight.sum())])
    return np.array(best)


def categorical_mode(rows):
    labels = []
    for column in rows.T:
        values, counts = np.unique(column, return_counts=True)
        labels.append(values[counts.argmax()])
    return labels


def fit_patterns(reference, count):
    unique = np.unique(reference, axis=0)
    if len(unique) < count:
        raise ValueError("There are fewer distinct category profiles than the requested number of patterns.")
    rng = np.random.default_rng(SEED + 1)
    best = None
    for _ in range(RESTARTS):
        modes = start_modes(unique, count, rng)
        for iteration in range(1, 51):
            assignment = distances(reference, modes).argmin(axis=1)
            if len(set(assignment)) < count:
                break
            updated = np.array([categorical_mode(reference[assignment == index]) for index in range(count)])
            if not np.array_equal(updated, modes):
                modes = updated
                continue
            normalized = tuple(sorted(map(tuple, modes.tolist())))
            cost = int(distances(reference, modes).min(axis=1).sum())
            candidate = (cost, normalized, iteration)
            if best is None or candidate < best:
                best = candidate
            break
    if best is None:
        raise ValueError("No restart found the requested number of stable, distinct category patterns.")
    return np.array(best[1]), best[2]


def holdout_partition(row_count):
    """Fixed seed split. The every-fifth position is stable across revisions:

    every card keeps its original fitting/holdout role as long as it remains
    in the batch, so original holdout cards never join the fitting set.
    """
    order = np.random.default_rng(SEED).permutation(row_count)
    holdout_positions = set(order[::5].tolist())
    return holdout_positions


def _build_records(rows, values, centers):
    count = len(centers)
    deltas = distances(values, centers)
    assigned = deltas.argmin(axis=1)
    mismatch = deltas.min(axis=1)
    ambiguous = (deltas == mismatch[:, None]).sum(axis=1) > 1
    labels = [f"S{i + 1}" for i in range(count)]
    records = []
    for index, row in enumerate(rows):
        differing = [field for field, actual, expected in zip(FIELDS, values[index], centers[assigned[index]])
                     if actual != expected]
        records.append({
            "id": row["id"], **{field: row[field] for field in FIELDS},
            "session_pattern": labels[assigned[index]], "mismatch_count": int(mismatch[index]),
            "differing_fields": ",".join(differing), "ambiguous": bool(ambiguous[index]),
            "review": bool(ambiguous[index] or mismatch[index] >= 2),
        })
    return records, labels, assigned, mismatch, ambiguous


def _prototype_tuples(centers, labels):
    # Prototypes are already ordered by their sorted mode combinations, so the
    # list position is the canonical identity of a pattern across revisions.
    return [
        (label, tuple(center.tolist()))
        for label, center in zip(labels, centers)
    ]


def evaluate(rows, params):
    values = np.asarray([[row[field] for field in FIELDS] for row in rows])
    holdout_positions = holdout_partition(len(rows))
    holdout = np.array([i for i in range(len(rows)) if i in holdout_positions])
    fitting = np.array([i for i in range(len(rows)) if i not in holdout_positions])
    centers, iterations = fit_patterns(values[fitting], params.pattern_count)
    records, labels, _assigned, mismatch, ambiguous = _build_records(rows, values, centers)
    return {
        "metrics": {
            "holdout_mean_mismatch_share": number(np.mean(mismatch[holdout]) / len(FIELDS)),
            "holdout_ambiguous_share": number(np.mean(ambiguous[holdout])),
            "fitted_patterns": len(centers),
        },
        "diagnostics": {
            "fitting_rows": len(fitting), "holdout_rows": len(holdout), "sample_seed": SEED, "restarts": RESTARTS,
            "stable_fit_iterations": iterations,
            "prototypes": [
                {"session_pattern": label, **dict(zip(FIELDS, center.tolist()))}
                for label, center in zip(labels, centers)
            ],
        },
        "records": records,
    }


def evaluate_revision(original_rows, withdrawn_ids, params):
    """Refit after a withdrawal.

    Withdrawn cards are removed entirely. Every remaining card keeps the
    fitting/holdout role it held in the original batch, so the surviving
    holdout cards stay evaluation-only and the refit only sees surviving
    training cards.
    """
    withdrawn = set(withdrawn_ids)
    unknown = sorted(withdrawn - {row["id"] for row in original_rows})
    if unknown:
        raise ValueError(f"Withdrawn card IDs are not part of this batch: {', '.join(unknown[:8])}.")
    holdout_positions = holdout_partition(len(original_rows))
    remaining = [
        (position, row) for position, row in enumerate(original_rows)
        if row["id"] not in withdrawn
    ]
    if not remaining:
        raise ValueError("A withdrawal cannot remove every observation from the batch.")
    fitting_indexes = [local for local, (position, _row) in enumerate(remaining) if position not in holdout_positions]
    holdout_indexes = [local for local, (position, _row) in enumerate(remaining) if position in holdout_positions]
    if not holdout_indexes:
        raise ValueError("The withdrawal removed every original holdout card; the gate can no longer be evaluated.")
    rows = [row for _position, row in remaining]
    values = np.asarray([[row[field] for field in FIELDS] for row in rows])
    centers, iterations = fit_patterns(values[np.array(fitting_indexes)], params.pattern_count)
    records, labels, _assigned, mismatch, ambiguous = _build_records(rows, values, centers)
    holdout = np.array(holdout_indexes)
    remaining_holdout_ids = [rows[i]["id"] for i in holdout_indexes]
    return {
        "metrics": {
            "holdout_mean_mismatch_share": number(np.mean(mismatch[holdout]) / len(FIELDS)),
            "holdout_ambiguous_share": number(np.mean(ambiguous[holdout])),
            "fitted_patterns": len(centers),
        },
        "diagnostics": {
            "fitting_rows": len(fitting_indexes), "holdout_rows": len(holdout_indexes),
            "withdrawn_rows": len(withdrawn), "sample_seed": SEED, "restarts": RESTARTS,
            "stable_fit_iterations": iterations,
            "remaining_holdout_ids": remaining_holdout_ids,
            "withdrawn_holdout_ids": sorted(
                row["id"] for position, row in enumerate(original_rows)
                if position in holdout_positions and row["id"] in withdrawn
            ),
            "prototypes": [
                {"session_pattern": label, **dict(zip(FIELDS, center.tolist()))}
                for label, center in zip(labels, centers)
            ],
        },
        "records": records,
    }


def holdout_mismatch_by_id(result, fallback_holdout_ids=None):
    """Per holdout card mismatch counts, keyed by card ID.

    Post-withdrawal reports name their surviving holdout cards explicitly.
    Revision-zero reports predate that field, so the caller can supply the
    holdout IDs derived from the original fixed-seed partition.
    """
    holdout_ids = set(result["diagnostics"].get("remaining_holdout_ids") or fallback_holdout_ids or ())
    return {
        record["id"]: record["mismatch_count"]
        for record in result["records"]
        if record["id"] in holdout_ids
    }


def holdout_ids_for(rows):
    """Card IDs that the fixed seed assigns to the evaluation-only split."""
    positions = holdout_partition(len(rows))
    return [row["id"] for position, row in enumerate(rows) if position in positions]


def prototype_signature(result):
    """Ordered (label, category combination) pairs used for revalidation."""
    return [
        (prototype["session_pattern"], tuple(prototype[field] for field in FIELDS))
        for prototype in result["diagnostics"]["prototypes"]
    ]
