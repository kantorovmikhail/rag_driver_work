from datetime import datetime
from uuid import UUID, NAMESPACE_URL, uuid5

from .models import GroundTruthEvent


class GroundTruthCollector:
    def __init__(self, driver_id: UUID, generation_run_id: UUID) -> None:
        self.driver_id = driver_id
        self.generation_run_id = generation_run_id
        self.events: list[GroundTruthEvent] = []

    def event_id(self, event_type: str, started_at: datetime) -> UUID:
        return uuid5(
            NAMESPACE_URL,
            f"{self.generation_run_id}/{self.driver_id}/{event_type}/{started_at.isoformat()}",
        )

    def add(
        self,
        event_type: str,
        started_at: datetime,
        ended_at: datetime | None = None,
        **attributes: object,
    ) -> GroundTruthEvent:
        event = GroundTruthEvent(
            id=self.event_id(event_type, started_at),
            generation_run_id=self.generation_run_id,
            dataset_revision=1,
            driver_id=self.driver_id,
            event_type=event_type,
            started_at=started_at,
            ended_at=ended_at,
            attributes={"source": "independent-generator-ground-truth", **attributes},
        )
        self.events.append(event)
        return event
