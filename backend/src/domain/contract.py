"""Input contract for 街头演出公用场位驻足观察排程."""
from pydantic import BaseModel, ConfigDict, Field


SLUG = 'yangyang-busker-session-prototypes'
TITLE = '街头演出公用场位驻足观察排程'
METHOD = 'K-modes 类别聚类'
TEAM = '星堤公共文化服务站五人街演场位协调组，负责开放广场和步行街的公共演出档期'
WORKFLOW = '巡场员只记场地类别、时段、演出时长档和观众驻足档。交叉表需要手工拼接，常见时段挤占观察名额，跨场地的相同活动模式也难被连续观察。'
DOWNSTREAM = '向公益场位协调员交接典型场次画像、稀有组合及分场地和时段的巡场观察顺序。'
RESOURCE = 'public-performance-session-categories'
SAMPLE_FILE = 'xingdi-public-performances-B31.csv'
MIN_ROWS = 35


class Observation(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False, strict=True)
    id: str = Field(min_length=1, max_length=48, pattern=r"^[A-Za-z0-9._-]+$")
    site_class: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9._-]+$")
    period: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9._-]+$")
    duration_band: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9._-]+$")
    audience_band: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9._-]+$")
    turnover_band: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9._-]+$")


class Parameters(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)
    pattern_count: int = Field(3, ge=2, le=6)


def normalize(rows):
    identifiers = {row["id"] for row in rows}
    if len(identifiers) != len(rows):
        raise ValueError("Observation IDs must be unique within a batch.")
    return rows
