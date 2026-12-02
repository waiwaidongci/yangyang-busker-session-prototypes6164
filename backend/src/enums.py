from enum import StrEnum


class Role(StrEnum):
    ANALYST = "analyst"
    REVIEWER = "reviewer"
    READER = "reader"


class RunState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class Verdict(StrEnum):
    APPROVE = "approve"
    REJECT = "reject"


class HandoffEventType(StrEnum):
    RELEASE_MANIFEST = "release_manifest"
    RELEASE_CSV = "release_csv"
    OBSERVATION_ROUNDS = "observation_rounds"


class ApprovalBasis(StrEnum):
    REVIEWER_APPROVAL = "reviewer_approval"
    CARRIED_APPROVAL = "carried_approval"
