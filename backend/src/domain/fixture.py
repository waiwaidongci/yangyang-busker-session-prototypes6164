"""Create non-identifying categorical notes for public sessions."""
import numpy as np


PROTOTYPES = (
    ("plaza", "midday", "brief", "few-stops", "high-turnover"),
    ("covered-walk", "afternoon", "standard", "steady-stops", "medium-turnover"),
    ("riverside", "evening", "extended", "many-stops", "low-turnover"),
)
FIELDS = ("site_class", "period", "duration_band", "audience_band", "turnover_band")


def sample_rows():
    rng = np.random.default_rng(21659)
    rows = []
    for i in range(180):
        mode = int(rng.choice(3, p=(0.43, 0.34, 0.23)))
        categories = list(PROTOTYPES[mode])
        for feature in range(len(FIELDS)):
            if rng.random() < (0.15 if feature < 2 else 0.08):
                replacement = (mode + int(rng.integers(1, 3))) % len(PROTOTYPES)
                categories[feature] = PROTOTYPES[replacement][feature]
        rows.append({"id": f"xd-session-{i + 1:03d}", **dict(zip(FIELDS, categories))})
    return rows
