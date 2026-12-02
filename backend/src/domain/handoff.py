"""Pick low-mismatch reference sessions followed by uncovered contrast examples."""
from collections import Counter, defaultdict


def plan(records, capacity):
    cells = defaultdict(list)
    for row in records:
        cells[(row["site_class"], row["period"], row["session_pattern"])].append(row)
    references = []
    contrasts = []
    for key, rows in cells.items():
        representative = min(rows, key=lambda row: (row["review"], row["mismatch_count"], row["id"]))
        references.append((representative, len(rows)))
        exceptional = [row for row in rows if row["review"] and row["id"] != representative["id"]]
        if exceptional:
            contrast = min(exceptional, key=lambda row: (-row["mismatch_count"], not row["ambiguous"], row["id"]))
            contrasts.append((contrast, len(rows)))

    patterns = Counter()
    locations = Counter()
    seen = set()

    def rank(candidate):
        row, population = candidate
        location = row["site_class"], row["period"]
        return (patterns[row["session_pattern"]], locations[location], -population, row["id"])

    items = []
    for candidates, task in ((references, "observe_reference"), (contrasts, "observe_category_contrast")):
        while candidates and len(items) < capacity:
            next_index = min(range(len(candidates)), key=lambda index: rank(candidates[index]))
            row, population = candidates.pop(next_index)
            patterns[row["session_pattern"]] += 1
            locations[row["site_class"], row["period"]] += 1
            seen.add((row["site_class"], row["period"], row["session_pattern"]))
            items.append({
                "id": row["id"], "site_class": row["site_class"], "period": row["period"],
                "session_pattern": row["session_pattern"], "session_examples": population,
                "duration_band": row["duration_band"], "audience_band": row["audience_band"], "task": task,
            })
    return {
        "items": items, "capacity_unit": "public_session_observations",
        "covered_site_period_patterns": len(seen), "eligible_site_period_patterns": len(cells),
        "open_reference_observations": len(references), "open_contrast_observations": len(contrasts),
    }
