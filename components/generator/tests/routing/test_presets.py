from routing.presets import PREDEFINED_ROUTES, get_predefined_waypoints


def test_predefined_routes_preserve_repeated_visits():
    waypoints = get_predefined_waypoints("full-kazakhstan")
    names = [point.name for point in waypoints]
    assert names == list(PREDEFINED_ROUTES["full-kazakhstan"])
    assert names.count("Astana") == 4
    assert names.count("Atyrau") == 2
