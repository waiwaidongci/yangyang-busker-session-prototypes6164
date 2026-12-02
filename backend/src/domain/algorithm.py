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


def evaluate(rows, params):
    values = np.asarray([[row[field] for field in FIELDS] for row in rows])
    by_id = np.array(sorted(range(len(rows)), key=lambda i: rows[i]["id"]))
    shuffled = np.random.default_rng(SEED).permutation(by_id)
    holdout = shuffled[::5]
    fitting = np.delete(shuffled, np.s_[::5])
    centers, iterations = fit_patterns(values[fitting], params.pattern_count)
    deltas = distances(values, centers)
    assigned = deltas.argmin(axis=1)
    mismatch = deltas.min(axis=1)
    ambiguous = (deltas == mismatch[:, None]).sum(axis=1) > 1
    labels = [f"S{i + 1}" for i in range(params.pattern_count)]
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
