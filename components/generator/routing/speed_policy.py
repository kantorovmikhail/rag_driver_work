from enum import Enum

from .models import AttributeSource, RoadAttribute, AttributeProvenance, RoadClassification


class SimulationSpeedPolicy:
    defaults = {
        RoadClassification.MOTORWAY: 90.0,
        RoadClassification.DIVIDED_ROAD: 80.0,
        RoadClassification.OTHER_ROAD: 70.0,
        RoadClassification.URBAN: 50.0,
        RoadClassification.UNKNOWN: 50.0,
    }

    def __init__(
        self,
        motorway_kmh: float = 90.0,
        divided_road_kmh: float = 80.0,
        other_road_kmh: float = 70.0,
        urban_kmh: float = 50.0,
        unknown_kmh: float = 50.0,
    ) -> None:
        self.defaults = {
            RoadClassification.MOTORWAY: motorway_kmh,
            RoadClassification.DIVIDED_ROAD: divided_road_kmh,
            RoadClassification.OTHER_ROAD: other_road_kmh,
            RoadClassification.URBAN: urban_kmh,
            RoadClassification.UNKNOWN: unknown_kmh,
        }

    def speed_for(
        self,
        classification: RoadClassification,
        explicit_speed_limit_kmh: float | None = None,
    ) -> RoadAttribute:
        policy_value = self.defaults[classification]
        if explicit_speed_limit_kmh is not None:
            value = min(policy_value, explicit_speed_limit_kmh)
            source = AttributeSource.OSM_TAG
            explanation = "The explicit OSM road speed limit constrains the simulation policy."
        else:
            value = policy_value
            source = AttributeSource.SIMULATION_DEFAULT
            explanation = "Simulation assumption for the normalized road classification."
        return RoadAttribute(
            name="simulation_speed_limit_kmh",
            value=value,
            provenance=AttributeProvenance(source=source, explanation=explanation),
        )
