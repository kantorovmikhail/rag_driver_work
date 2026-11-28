from .models import (
    AttributeProvenance,
    AttributeSource,
    RoadAttribute,
    RoadClassification,
)


def classify_road(provider_class: str | None, *, urban: bool | None = None) -> RoadClassification:
    if provider_class:
        value = provider_class.lower()
        if value in {"motorway"}:
            return RoadClassification.MOTORWAY
        if value in {"trunk", "primary", "secondary"}:
            if urban is True:
                return RoadClassification.URBAN
            return RoadClassification.DIVIDED_ROAD
        if value in {"tertiary", "residential", "service", "living_street", "road", "unclassified"}:
            return RoadClassification.URBAN if urban is True else RoadClassification.OTHER_ROAD
    return RoadClassification.UNKNOWN


def unknown_attribute(name: str) -> RoadAttribute:
    return RoadAttribute(
        name=name,
        value=None,
        provenance=AttributeProvenance(
            source=AttributeSource.UNKNOWN,
            confidence=0.0,
            explanation="The selected routing provider did not return this attribute.",
        ),
    )


def normalized_attribute(name: str, value: object, source: AttributeSource, explanation: str) -> RoadAttribute:
    return RoadAttribute(
        name=name,
        value=value,
        provenance=AttributeProvenance(source=source, explanation=explanation),
    )
