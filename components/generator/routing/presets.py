from .models import Waypoint


CITIES: dict[str, Waypoint] = {
    "Astana": Waypoint(name="Astana", waypoint_id="KZ-astana", latitude=51.169392, longitude=71.449074),
    "Karaganda": Waypoint(name="Karaganda", waypoint_id="KZ-karaganda", latitude=49.8047, longitude=73.1094),
    "Almaty": Waypoint(name="Almaty", waypoint_id="KZ-almaty", latitude=43.238293, longitude=76.945465),
    "Shymkent": Waypoint(name="Shymkent", waypoint_id="KZ-shymkent", latitude=42.3155, longitude=69.5869),
    "Kyzylorda": Waypoint(name="Kyzylorda", waypoint_id="KZ-kyzylorda", latitude=44.8488, longitude=65.4823),
    "Zhezkazgan": Waypoint(name="Zhezkazgan", waypoint_id="KZ-zhezkazgan", latitude=47.7985, longitude=67.7158),
    "Pavlodar": Waypoint(name="Pavlodar", waypoint_id="KZ-pavlodar", latitude=52.2873, longitude=76.9674),
    "Kostanay": Waypoint(name="Kostanay", waypoint_id="KZ-kostanay", latitude=53.2144, longitude=63.6246),
    "Petropavlovsk": Waypoint(name="Petropavlovsk", waypoint_id="KZ-petropavlovsk", latitude=54.8751, longitude=69.1628),
    "Uralsk": Waypoint(name="Uralsk", waypoint_id="KZ-uralsk", latitude=51.2333, longitude=51.3654),
    "Atyrau": Waypoint(name="Atyrau", waypoint_id="KZ-atyray", latitude=47.1070, longitude=51.8840),
    "Aktau": Waypoint(name="Aktau", waypoint_id="KZ-aktau", latitude=43.6354, longitude=51.1698),
}


PREDEFINED_ROUTES: dict[str, tuple[str, ...]] = {
    "short": ("Astana", "Karaganda"),
    "southern": (
        "Astana", "Karaganda", "Almaty", "Shymkent", "Kyzylorda",
        "Zhezkazgan", "Karaganda", "Pavlodar", "Astana",
    ),
    "northern": ("Astana", "Kostanay", "Petropavlovsk", "Astana"),
    "western": ("Astana", "Uralsk", "Atyrau", "Aktau", "Atyrau", "Uralsk", "Astana"),
    "full-kazakhstan": (
        "Astana", "Karaganda", "Almaty", "Shymkent", "Kyzylorda",
        "Zhezkazgan", "Karaganda", "Pavlodar", "Astana", "Kostanay",
        "Petropavlovsk", "Astana", "Uralsk", "Atyrau", "Aktau",
        "Atyrau", "Uralsk", "Astana",
    ),
}


def get_predefined_waypoints(route_id: str) -> list[Waypoint]:
    if route_id not in PREDEFINED_ROUTES:
        raise KeyError(route_id)
    return [CITIES[name] for name in PREDEFINED_ROUTES[route_id]]
