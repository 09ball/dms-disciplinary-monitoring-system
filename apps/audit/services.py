from datetime import datetime

from django.db import transaction
from django.utils import timezone

from .models import SYSTEM_ACTIONS, SYSTEM_ENTITY, AuditAction, AuditTrail


def write_audit(
    *,
    actor,
    action: str,
    entity_name: str,
    record_id: int,
    at: datetime | None = None,
) -> AuditTrail:
    if action not in AuditAction.values:
        raise ValueError(f"Unknown audit action: {action!r}")
    if not entity_name:
        raise ValueError("An audit entry needs an entity name.")

    if action in SYSTEM_ACTIONS:
        if actor is not None:
            raise ValueError(f"{action} is a system action and must not have an actor.")
        if entity_name != SYSTEM_ENTITY:
            raise ValueError(f"{action} concerns a {SYSTEM_ENTITY}, not a {entity_name}.")
    elif actor is None:
        raise ValueError(f"{action} is performed by a person; an actor is required.")

    with transaction.atomic():
        return AuditTrail.objects.create(
            performed_by=actor,
            action=action,
            entity_name=entity_name,
            record_id=record_id,
            performed_at=at or timezone.now(),
        )
