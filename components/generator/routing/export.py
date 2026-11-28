import json
from pathlib import Path

from .models import RoadClassification, RouteSnapshot


def export_json(snapshot: RouteSnapshot, path: str | Path) -> Path:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        json.dumps(snapshot.model_dump(mode="json"), indent=2, sort_keys=True, ensure_ascii=False),
        encoding="utf-8",
    )
    return destination


def export_geojson(snapshot: RouteSnapshot, path: str | Path) -> Path:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    colors = {
        RoadClassification.MOTORWAY: "#2563eb",
        RoadClassification.DIVIDED_ROAD: "#16a34a",
        RoadClassification.OTHER_ROAD: "#d97706",
        RoadClassification.URBAN: "#7c3aed",
        RoadClassification.UNKNOWN: "#6b7280",
    }
    features: list[dict[str, object]] = []
    for segment in snapshot.road_segments:
        coordinates = [
            [point.longitude, point.latitude]
            for point in snapshot.geometry[
                segment.geometry_index_start: segment.geometry_index_end + 1
            ]
        ]
        if len(coordinates) < 2:
            continue
        features.append({
            "type": "Feature",
            "properties": {
                "segment_id": segment.segment_id,
                "road_classification": segment.normalized_class.value,
                "length_meters": segment.length_meters,
                "stroke": colors[segment.normalized_class],
                "simulation_speed_limit_kmh":
                    segment.attributes.get("simulation_speed_limit_kmh").value
                    if segment.attributes.get("simulation_speed_limit_kmh") else None,
                "explicit_speed_limit_kmh":
                    segment.attributes.get("explicit_speed_limit_kmh").value
                    if segment.attributes.get("explicit_speed_limit_kmh") else None,
                "osm_way_id":
                    segment.attributes.get("osm_way_id").value
                    if segment.attributes.get("osm_way_id") else None,
                "attribute_sources":
                    {
                        key: attribute.provenance.source.value
                        for key, attribute in segment.attributes.items()
                    },
            },
            "geometry": {"type": "LineString", "coordinates": coordinates},
        })
    for index, waypoint in enumerate(snapshot.waypoints):
        features.append({
            "type": "Feature",
            "properties": {"name": waypoint.name, "order": index + 1},
            "geometry": {
                "type": "Point",
                "coordinates": [waypoint.longitude, waypoint.latitude],
            },
        })
    geojson = {"type": "FeatureCollection", "features": features}
    destination.write_text(
        json.dumps(geojson, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return destination


def export_html(snapshot: RouteSnapshot, path: str | Path) -> Path:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        import folium
    except ImportError as exc:
        raise RuntimeError("Folium is required for HTML route export") from exc

    center = snapshot.geometry[len(snapshot.geometry) // 2]
    map_object = folium.Map(
        location=[center.latitude, center.longitude],
        zoom_start=5,
        tiles="OpenStreetMap",
    )
    colors = {
        RoadClassification.MOTORWAY: "blue",
        RoadClassification.DIVIDED_ROAD: "green",
        RoadClassification.OTHER_ROAD: "orange",
        RoadClassification.URBAN: "purple",
        RoadClassification.UNKNOWN: "gray",
    }
    for segment in snapshot.road_segments:
        coordinates = [
            [point.latitude, point.longitude]
            for point in snapshot.geometry[
                segment.geometry_index_start: segment.geometry_index_end + 1
            ]
        ]
        if len(coordinates) >= 2:
            simulation_speed = (
                segment.attributes["simulation_speed_limit_kmh"].value
                if "simulation_speed_limit_kmh" in segment.attributes else None
            )
            explicit_speed = (
                segment.attributes["explicit_speed_limit_kmh"].value
                if "explicit_speed_limit_kmh" in segment.attributes else None
            )
            way_id = (
                segment.attributes["osm_way_id"].value
                if "osm_way_id" in segment.attributes else None
            )
            folium.PolyLine(
                coordinates,
                color=colors[segment.normalized_class],
                weight=5,
                tooltip=(
                    f"{segment.normalized_class.value}<br>"
                    f"Simulation: {simulation_speed if simulation_speed is not None else 'UNKNOWN'} km/h<br>"
                    f"Explicit: {explicit_speed if explicit_speed is not None else 'UNKNOWN'} km/h<br>"
                    f"OSM way: {way_id if way_id is not None else 'UNKNOWN'}"
                ),
            ).add_to(map_object)
    legend = """
    <div style="position: fixed; bottom: 30px; left: 30px; z-index: 1000;
                    background: white; padding: 10px; border: 2px solid #777;">
    <b>Road classification</b><br>
    <span style="color:blue">━━</span> Motorway<br>
    <span style="color:green">━━</span> Divided road<br>
    <span style="color:orange">━━</span> Other road<br>
    <span style="color:purple">━━</span> Urban<br>
    <span style="color:gray">━━</span> Unknown
    </div>
    """
    folium.map.Marker(
            location=[center.latitude, center.longitude],
            icon=folium.DivIcon(html=legend),
    ).add_to(map_object)
    for index, waypoint in enumerate(snapshot.waypoints):
        folium.Marker(
            location=[waypoint.latitude, waypoint.longitude],
            popup=f"{index + 1}. {waypoint.name}",
            tooltip=waypoint.name,
        ).add_to(map_object)
    folium.map.LayerControl().add_to(map_object)
    map_object.save(destination)
    return destination
