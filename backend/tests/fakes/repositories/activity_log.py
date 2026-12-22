"""ABOUTME: In-memory ActivityLogRepository
ABOUTME: Part of the tests.fakes package of in-memory test doubles"""

import uuid
from collections.abc import Collection

from opendlp.domain.activity_log import ActivityLogEntry, ActorKind
from opendlp.service_layer.repositories import ActivityCursor, ActivityLogRepository, LastActivity
from tests.fakes.repositories.base import FakeRepository


class FakeActivityLogRepository(FakeRepository, ActivityLogRepository):
    """Fake in-memory ActivityLogRepository. Numbers the entries as they are added, as the database does."""

    def add(self, item: ActivityLogEntry) -> None:
        if item.seq is None:
            item.seq = max((entry.seq or 0 for entry in self._items), default=0) + 1
        super().add(item)

    def _latest_first(self) -> list[ActivityLogEntry]:
        return sorted(self._items, key=lambda entry: (entry.occurred_at, entry.seq), reverse=True)

    def list_for_assembly(
        self,
        assembly_id: uuid.UUID,
        *,
        include_personal_data: bool,
        types: Collection[str] = (),
        subject_id: uuid.UUID | None = None,
        actor_user_id: uuid.UUID | None = None,
        before: ActivityCursor | None = None,
        limit: int = 50,
    ) -> list[ActivityLogEntry]:
        found = [
            entry
            for entry in self._latest_first()
            if entry.assembly_id == assembly_id
            and (include_personal_data or not entry.personal_data)
            and (not types or entry.activity_type in types)
            and (subject_id is None or entry.subject_id == subject_id)
            and (actor_user_id is None or entry.actor_user_id == actor_user_id)
            and (before is None or (entry.occurred_at, entry.seq) < (before.occurred_at, before.seq))
        ]
        return found[:limit]

    def exists(
        self,
        assembly_id: uuid.UUID,
        activity_type: str,
        *,
        include_personal_data: bool,
        subject_id: uuid.UUID | None = None,
    ) -> bool:
        return bool(
            self.list_for_assembly(
                assembly_id, include_personal_data=include_personal_data, types=(activity_type,), subject_id=subject_id
            )
        )

    def last_activity(
        self, assembly_ids: Collection[uuid.UUID], actor_kinds: Collection[ActorKind]
    ) -> dict[uuid.UUID, LastActivity]:
        kinds = {kind.value for kind in actor_kinds}
        latest: dict[uuid.UUID, LastActivity] = {}
        for entry in self._latest_first():
            if entry.assembly_id in assembly_ids and entry.actor_kind in kinds:
                latest.setdefault(
                    entry.assembly_id, LastActivity(entry.occurred_at, entry.actor_kind, entry.actor_user_id)
                )
        return latest
