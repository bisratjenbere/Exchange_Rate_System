from enum import Enum


class ValidationStatus(str, Enum):
    VALIDATED = "validated"
    WARNING   = "warning"
    REJECTED  = "rejected"
