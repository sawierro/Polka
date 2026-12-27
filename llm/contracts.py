"""Public failure codes. Messages must be application-owned strings."""
from enum import StrEnum


class Status(StrEnum):
    SUCCESS='SUCCESS'
    PARTIAL='PARTIAL'
    REFUSED='REFUSED'
    TRUNCATED='TRUNCATED'
    INVALID='INVALID'
    CANCELLED='CANCELLED'
    TIMEOUT='TIMEOUT'
    LIMIT='LIMIT'
    UNAVAILABLE='UNAVAILABLE'
    RATE_LIMITED='RATE_LIMITED'


class Failure(ValueError):
    def __init__(self,status,message):
        super().__init__(message)
        self.status=status
