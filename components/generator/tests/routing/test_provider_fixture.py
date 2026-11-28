from routing.valhalla_provider import RoutingProviderError, ValhallaRoutingProvider


def test_invalid_response_is_reported(monkeypatch):
    provider = ValhallaRoutingProvider(retries=0)

    def fake_request(path, payload):
        return {}

    monkeypatch.setattr(provider, "_request", fake_request)
    try:
        from routing.models import TruckRoutingConfig, Waypoint
        provider.build_route(
            "fixture",
            [
                Waypoint(name="A", latitude=51.0, longitude=71.0),
                Waypoint(name="B", latitude=52.0, longitude=72.0),
            ],
            TruckRoutingConfig(),
        )
    except RoutingProviderError as exc:
        assert "omitted trip" in str(exc)
    else:
        raise AssertionError("invalid provider response was accepted")
