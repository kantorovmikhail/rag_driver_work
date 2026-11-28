from routing.trace_normalization import classify_trace_edge, parse_speed_limit_kmh
from routing.models import RoadClassification


def test_motorway_classification_and_explicit_speed():
    classification, attributes = classify_trace_edge(
        {
            "road_class": "motorway",
            "way_id": 123,
            "speed": 110,
            "speed_limit": 90,
            "lane_count": 3,
            "surface": "paved",
            "toll": False,
            "bridge": False,
            "tunnel": False,
        },
        {"highway": "motorway", "maxspeed:hgv": "80"},
    )
    assert classification == RoadClassification.MOTORWAY
    assert attributes["explicit_speed_limit_kmh"].value == 80
    assert attributes["simulation_speed_limit_kmh"].value == 80


def test_primary_is_other_road_without_confirmed_divider():
    classification, attributes = classify_trace_edge(
        {"road_class": "primary", "way_id": 456, "lane_count": 4},
        {"highway": "primary", "lanes": "4", "oneway": "yes"},
    )
    assert classification == RoadClassification.OTHER_ROAD
    assert attributes["lane_count"].value == 4


def test_explicit_dual_carriageway_is_divided():
    classification, _ = classify_trace_edge(
        {"road_class": "trunk", "way_id": 789},
        {"highway": "trunk", "dual_carriageway": "yes"},
    )
    assert classification == RoadClassification.DIVIDED_ROAD


def test_speed_limit_parser_handles_kmh_and_mph():
    assert parse_speed_limit_kmh("90 km/h") == 90
    assert parse_speed_limit_kmh("60 mph") == 60 * 1.609344
    assert parse_speed_limit_kmh("signals") is None
