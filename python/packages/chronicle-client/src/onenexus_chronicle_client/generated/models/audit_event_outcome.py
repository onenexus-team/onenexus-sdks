from enum import Enum

class AuditEventOutcome(str, Enum):
    Success = "success",
    Denied = "denied",
    Failed = "failed",

