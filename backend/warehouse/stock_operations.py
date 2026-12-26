"""Durable request arbitration and shared stock-command persistence."""

from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from hashlib import sha256
from json import dumps
from typing import ClassVar, Protocol
from uuid import UUID, uuid4

from django.db import connection, transaction
from django.utils import timezone
from rest_framework_simplejwt.exceptions import AuthenticationFailed, TokenError
from rest_framework_simplejwt.tokens import Token

from accounts.models import User
from accounts.roles import Capability
from accounts.sessions import session_is_live
from core.exceptions import DomainError
from warehouse.catalog_rules import InvalidCatalogValue, text_value
from warehouse.mode import WarehouseMode, require_mode
from warehouse.models import (
    Adjustment,
    AuditLog,
    AuditOutcome,
    OperationRequest,
    OperationStatus,
    RevisedMovement,
    RevisedPallet,
    StockCount,
    StockLedgerEntry,
)

BIGINT_MAX = (1 << 63) - 1


def validate_bounded_integer(value: int, label: str, minimum: int) -> None:
    if type(value) is not int or not minimum <= value <= BIGINT_MAX:
        raise InvalidCatalogValue(f"Enter a valid {label}.")


@dataclass(frozen=True)
class PalletCommand:
    code: str
    expected_revision: int

    def __post_init__(self):
        object.__setattr__(self, "code", text_value(self.code, "pallet code", max_length=32))
        validate_bounded_integer(self.expected_revision, "pallet revision", 0)


@dataclass(frozen=True)
class Violation:
    code: str
    message: str
    subject_id: int = 0
    subject_type: str = "revisedpallet"


class StockRejected(Exception):
    def __init__(self, violation: Violation):
        self.violation = violation
        super().__init__(violation.message)


class StockWriteDenied(DomainError):
    status_code = 403
    code = "stock_write_denied"
    default_message = "An active stock operator is required."


class RequestKeyConflict(DomainError):
    code = "request_key_conflict"
    default_message = "This request key was already used for different command data."


@dataclass(frozen=True)
class RecordedOutcome:
    payload: dict
    rejected: bool

    @property
    def status_code(self) -> int:
        return 409 if self.rejected else 200


@dataclass(frozen=True)
class MovementPosting:
    event: RevisedMovement
    lot_deltas: Sequence[tuple[int, int]]


@dataclass(frozen=True)
class AdjustmentPosting:
    adjustment: Adjustment
    lot_deltas: Sequence[tuple[int, int]]


@dataclass(frozen=True)
class StockEffects:
    pallet: RevisedPallet
    before: dict
    after: dict
    posting: MovementPosting | None = None
    subject: StockCount | Adjustment | None = None
    adjustment_posting: AdjustmentPosting | None = None


class StockOperation[State](Protocol):
    command_type: ClassVar[str]
    rules: Sequence[Callable[[State], Violation | None]]

    def lock(self) -> State: ...
    def apply(self, state: State, actor_id: int) -> StockEffects: ...


def _authorize(actor: User, session: Token | None, capability: Capability) -> None:
    current = User.objects.filter(pk=actor.pk, is_active=True).first()
    if current is None or not current.has_capability(capability):
        raise StockWriteDenied()
    if session is not None:
        try:
            session.check_exp(current_time=timezone.now())
        except TokenError as error:
            raise AuthenticationFailed("This session has expired.", "session_expired") from error
        if not session_is_live(current, session):
            raise AuthenticationFailed("This session has ended.", "session_revoked")
    require_mode(WarehouseMode.REVISED)


def _check_fingerprint(request: OperationRequest, fingerprint: str) -> None:
    if request.fingerprint != fingerprint:
        raise RequestKeyConflict()


def _recorded(request: OperationRequest) -> RecordedOutcome:
    if request.status not in (OperationStatus.SUCCEEDED, OperationStatus.REJECTED):
        raise RuntimeError("The stock request has no terminal outcome.")
    return RecordedOutcome(request.result_payload, request.status == OperationStatus.REJECTED)


def _post_ledger(request: OperationRequest, effects: StockEffects) -> None:
    if effects.posting is not None:
        movement = effects.posting.event
        movement.operation_request = request
        movement.actor_id = request.actor_id
        movement.pallet = effects.pallet
        movement.save(force_insert=True)
        StockLedgerEntry.objects.bulk_create(
            [
                StockLedgerEntry(
                    pallet=effects.pallet,
                    lot_id=lot_id,
                    actor_id=request.actor_id,
                    posted_at=movement.occurred_at,
                    movement=movement,
                    units_delta=delta,
                )
                for lot_id, delta in effects.posting.lot_deltas
            ]
        )
    if effects.adjustment_posting is not None:
        posting = effects.adjustment_posting
        StockLedgerEntry.objects.bulk_create(
            [
                StockLedgerEntry(
                    pallet=effects.pallet,
                    actor_id=request.actor_id,
                    lot_id=lot_id,
                    posted_at=posting.adjustment.reviewed_at,
                    adjustment=posting.adjustment,
                    units_delta=delta,
                )
                for lot_id, delta in posting.lot_deltas
            ]
        )


def _succeed(request: OperationRequest, effects: StockEffects) -> RecordedOutcome:
    _post_ledger(request, effects)
    subject = effects.subject or effects.pallet
    AuditLog.objects.create(
        actor_id=request.actor_id,
        action=request.command_type,
        subject_type=subject._meta.model_name,
        subject_id=subject.pk,
        before=effects.before,
        after=effects.after,
    )
    request.status = OperationStatus.SUCCEEDED
    request.finished_at = timezone.now()
    request.result_payload = {
        "reference": str(uuid4()),
        "code": effects.pallet.code,
        "state": effects.pallet.state,
        "revision": str(effects.pallet.revision),
    }
    if effects.subject is not None:
        request.result_payload["subject_id"] = str(subject.pk)
    request.save(update_fields=["status", "finished_at", "result_payload"])
    return _recorded(request)


@transaction.atomic(durable=True)
def _claim(actor: User, key: UUID, operation: StockOperation, fingerprint: str) -> int:
    request, _ = OperationRequest.objects.get_or_create(
        actor_id=actor.pk,
        request_key=key,
        defaults={"command_type": operation.command_type, "fingerprint": fingerprint},
    )
    return request.pk


@transaction.atomic(durable=True)
def _attempt(
    request_id: int,
    actor: User,
    session: Token | None,
    operation: StockOperation,
    fingerprint: str,
    capability: Capability,
) -> RecordedOutcome | None:
    request = OperationRequest.objects.select_for_update().get(pk=request_id)
    _authorize(actor, session, capability)
    _check_fingerprint(request, fingerprint)
    if request.status in (OperationStatus.SUCCEEDED, OperationStatus.REJECTED):
        return _recorded(request)
    if request.status == OperationStatus.REJECTION_PENDING:
        return None
    try:
        with transaction.atomic():
            state = operation.lock()
            _authorize(actor, session, capability)
            for rule in operation.rules:
                if violation := rule(state):
                    raise StockRejected(violation)
            effects = operation.apply(state, actor.pk)
            _authorize(actor, session, capability)
            return _succeed(request, effects)
    except StockRejected as error:
        # The stock savepoint has rolled back. The outer request lock still protects this key.
        _authorize(actor, session, capability)
        request.status = OperationStatus.REJECTION_PENDING
        request.pending_rejection = asdict(error.violation)
        request.save(update_fields=["status", "pending_rejection"])
        return None


@transaction.atomic(durable=True)
def _finalize_rejection(
    request_id: int, actor: User, session: Token | None, capability: Capability
) -> RecordedOutcome:
    request = OperationRequest.objects.select_for_update().get(pk=request_id)
    _authorize(actor, session, capability)
    if request.status == OperationStatus.REJECTION_PENDING:
        pending = Violation(**request.pending_rejection)
        audit = AuditLog.objects.create(
            actor_id=request.actor_id,
            action=request.command_type,
            subject_type=pending.subject_type,
            subject_id=pending.subject_id,
            outcome=AuditOutcome.REJECTED,
            reason_code=pending.code,
            reason=pending.message,
            public_reference=uuid4(),
        )
        request.rejection_audit = audit
        request.finished_at = timezone.now()
        request.result_payload = {
            "error": {
                "code": pending.code,
                "message": pending.message,
                "reference": str(audit.public_reference),
            }
        }
        request.pending_rejection = None
        request.status = OperationStatus.REJECTED
        request.save(
            update_fields=[
                "rejection_audit",
                "finished_at",
                "result_payload",
                "pending_rejection",
                "status",
            ]
        )
    return _recorded(request)


def execute_stock_operation(
    operation: StockOperation,
    *,
    actor: User,
    request_key: UUID,
    session: Token | None = None,
) -> RecordedOutcome:
    if connection.in_atomic_block or not connection.get_autocommit():
        raise RuntimeError("Stock operations require an autocommit caller.")
    if not isinstance(request_key, UUID):
        raise ValueError("A UUID request key is required.")
    capability = getattr(operation, "capability", Capability.OPERATE_STOCK)
    _authorize(actor, session, capability)
    canonical = dumps(
        {
            "version": 1,
            "command": operation.command_type,
            "data": asdict(operation),
        },
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    fingerprint = sha256(canonical.encode()).hexdigest()
    request_id = _claim(actor, request_key, operation, fingerprint)
    result = _attempt(request_id, actor, session, operation, fingerprint, capability)
    if result is None:
        result = _finalize_rejection(request_id, actor, session, capability)
    _authorize(actor, session, capability)
    return result
