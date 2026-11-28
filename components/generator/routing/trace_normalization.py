from .models import (
    AttributeProvenance,
    AttributeSource,
    RoadAttribute,
    RoadClassification,
)
from .road_attributes import normalized_attribute, unknown_attribute
from .speed_policy import SimulationSpeedPolicy


def parse_speed_limit_kmh(value: object) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().lower()
    if text.isdigit():
        return float(text)
    if text.endswith(" mph"):
        try:
            return float(text[:-4]) * 1.609344
        except ValueError:
            return None
    if text.endswith("km/h"):
        try:
            return float(text[:-4].strip())
        except ValueError:
            return None
    return None


def classify_trace_edge(
    edge: dict[str, object],
    osm_tags: dict[str, str] | None = None,
) -> tuple[RoadClassification, dict[str, RoadAttribute]]:
    osm_tags = osm_tags or {}
    provider_class = str(edge.get("road_class")) if edge.get("road_class") is not None else None
    highway = osm_tags.get("highway")
    dual = osm_tags.get("dual_carriageway", "").lower() in {"yes", "true", "1"}
    highway_divider = dual or osm_tags.get("oneway") == "yes" and highway in {"motorway", "trunk"}

    if provider_class == "motorway" or highway == "motorway":
        classification = RoadClassification.MOTORWAY
        source = AttributeSource.OSM_TAG if highway == "motorway" else AttributeSource.PROVIDER
        confidence = 0.95 if highway == "motorway" else 0.8
        explanation = "Explicit motorway functional class." if highway == "motorway" else "Valhalla road class reports motorway."
    elif highway_divider:
        classification = RoadClassification.DIVIDED_ROAD
        source = AttributeSource.OSM_TAG
        confidence = 0.9
        explanation = "An explicit dual carriageway tag or motorway/trunk with oneway context indicates separation."
    elif highway in {"residential", "living_street", "service"}:
        classification = RoadClassification.URBAN
        source = AttributeSource.OSM_TAG
        confidence = 0.75
        explanation = "The OSM highway tag indicates a likely urban or residential road."
    elif provider_class in {"trunk", "primary", "secondary", "tertiary"}:
        classification = RoadClassification.OTHER_ROAD
        source = AttributeSource.PROVIDER
        confidence = 0.7
        explanation = "Valhalla functional class; no confirmed physical divider or urban boundary."
    else:
        classification = RoadClassification.UNKNOWN
        source = AttributeSource.UNKNOWN
        confidence = 0.0
        explanation = "No reliable functional class or physical-separation evidence was available."

    road_class_attribute = normalized_attribute(
        "road_class",
        provider_class,
        AttributeSource.PROVIDER,
        "Returned by Valhalla trace_attributes edge.",
    )
    way_id_attribute = normalized_attribute(
        "osm_way_id",
        edge.get("way_id"),
        AttributeSource.PROVIDER,
        "Returned by Valhalla trace_attributes edge.",
    ) if edge.get("way_id") is not None else unknown_attribute("osm_way_id")

    speed_limit = None
    speed_source = AttributeSource.UNKNOWN
    for key in ("maxspeed:hgv", "maxspeed"):
        if key in osm_tags:
            speed_limit = parse_speed_limit_kmh(osm_tags[key])
            if speed_limit is not None:
                speed_source = AttributeSource.OSM_TAG
                break
    if speed_limit is None and edge.get("speed_limit") is not None:
        speed_limit = parse_speed_limit_kmh(edge["speed_limit"])
        if speed_limit is not None:
            speed_source = AttributeSource.PROVIDER

    speed_limit_attribute = normalized_attribute(
        "explicit_speed_limit_kmh",
        speed_limit,
        speed_source,
        "Explicit lower HGV/general road speed tag." if speed_source == AttributeSource.OSM_TAG
        else "Returned by Valhalla trace_attributes edge.",
    ) if speed_limit is not None else unknown_attribute("explicit_speed_limit_kmh")

    routing_speed = edge.get("speed")
    routing_attribute = normalized_attribute(
        "provider_routing_speed_kmh",
        routing_speed,
        AttributeSource.PROVIDER,
        "Valhalla routing speed estimate; not a legal speed limit.",
    ) if routing_speed is not None else unknown_attribute("provider_routing_speed_kmh")

    policy = SimulationSpeedPolicy()
    simulation_attribute = policy.speed_for(classification, speed_limit)

    attributes = {
        "road_class": road_class_attribute,
        "osm_way_id": way_id_attribute,
        "explicit_speed_limit_kmh": speed_limit_attribute,
        "provider_routing_speed_kmh": routing_attribute,
        "simulation_speed_limit_kmh": simulation_attribute,
        "lane_count": normalized_attribute(
            "lane_count", edge["lane_count"], AttributeSource.PROVIDER,
            "Returned by Valhalla trace_attributes edge.",
        ) if edge.get("lane_count") is not None else unknown_attribute("lane_count"),
        "surface": normalized_attribute(
            "surface", edge["surface"], AttributeSource.PROVIDER,
            "Returned by Valhalla trace_attributes edge.",
        ) if edge.get("surface") is not None else unknown_attribute("surface"),
        "toll": normalized_attribute(
            "toll", bool(edge["toll"]), AttributeSource.PROVIDER,
            "Returned by Valhalla trace_attributes edge.",
        ) if edge.get("toll") is not None else unknown_attribute("toll"),
        "bridge": normalized_attribute(
            "bridge", bool(edge["bridge"]), AttributeSource.PROVIDER,
            "Returned by Valhalla trace_attributes edge.",
        ) if edge.get("bridge") is not None else unknown_attribute("bridge"),
        "tunnel": normalized_attribute(
            "tunnel", bool(edge["tunnel"]), AttributeSource.PROVIDER,
            "Returned by Valhalla trace_attributes edge.",
        ) if edge.get("tunnel") is not None else unknown_attribute("tunnel"),
    }
    attributes["normalized_class"] = normalized_attribute(
        "normalized_class",
        classification.value,
        source,
        explanation,
    )
    return classification, attributes
