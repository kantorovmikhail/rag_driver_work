from abc import ABC, abstractmethod

from .models import RouteSnapshot, TruckRoutingConfig, Waypoint


class RoutingProvider(ABC):
    @abstractmethod
    def health_check(self) -> bool:
        raise NotImplementedError

    @abstractmethod
    def capabilities(self) -> dict[str, object]:
        raise NotImplementedError

    @abstractmethod
    def build_route(
        self,
        route_name: str,
        waypoints: list[Waypoint],
        truck: TruckRoutingConfig,
    ) -> RouteSnapshot:
        raise NotImplementedError

    @abstractmethod
    def get_route_attributes(
        self,
        snapshot: RouteSnapshot,
    ) -> dict[str, object]:
        raise NotImplementedError
