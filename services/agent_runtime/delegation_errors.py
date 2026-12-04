"""One vocabulary for every way a delegation can be refused.

The caller needs to tell three situations apart and they must not blur into one
``Exception``:

``DelegationDenied``
    The delegation is not permitted. Retrying it unchanged will be refused
    again. This is an answer about authority, not a failure.

``DelegationLimitExceeded``
    A budget or a count is exhausted right now. Retrying later, or after some
    other run finishes, may succeed.

``DelegationBudgetError``
    The resource reservation itself is wrong (idempotency key reuse with
    different parameters, an unknown reservation state). A bug, not a policy.

Everything else propagates untouched so genuine faults are not disguised as
policy refusals.
"""

from __future__ import annotations


class DelegationError(RuntimeError):
    """Base class for every refusal to delegate."""


class DelegationDenied(DelegationError):
    """The target Agent is not a legal delegate for this parent."""


class DelegationLimitExceeded(DelegationError):
    """A count or budget limit would be exceeded."""

    def __init__(self, message: str, *, kind: str = "") -> None:
        super().__init__(message)
        #: ``depth`` / ``children`` / ``total_runs`` / ``concurrency`` / ``budget``.
        self.kind = kind


class DelegationBudgetError(DelegationError):
    """The reservation operation is invalid, not merely out of budget."""


class ReservationConflict(DelegationBudgetError):
    """The same idempotency key was reused with different parameters."""


class ReservationStateError(DelegationBudgetError):
    """A settle/release was attempted on a reservation that is not RESERVED."""


class DelegateStepError(DelegationError):
    """The delegate step itself is malformed."""


__all__ = [
    "DelegationError",
    "DelegationDenied",
    "DelegationLimitExceeded",
    "DelegationBudgetError",
    "ReservationConflict",
    "ReservationStateError",
    "DelegateStepError",
]
