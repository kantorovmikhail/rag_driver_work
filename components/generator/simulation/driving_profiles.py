from dataclasses import dataclass


@dataclass(frozen=True)
class DrivingProfileParameters:
    name: str
    target_low_ratio: float
    target_high_ratio: float
    acceleration_mps2: float
    deceleration_mps2: float
    variability_kmh: float


PROFILE_PARAMETERS = {
    "CALM": DrivingProfileParameters("CALM", 0.80, 0.90, 0.40, 0.70, 3.0),
    "MODERATE": DrivingProfileParameters("MODERATE", 0.90, 0.98, 0.55, 0.80, 4.0),
    "AGGRESSIVE": DrivingProfileParameters("AGGRESSIVE", 0.95, 1.00, 0.75, 1.00, 5.0),
}


def resolve_profile(
    profile_name: str,
    driver_index: int,
    custom_profile: object | None = None,
) -> DrivingProfileParameters:
    if profile_name == "MIXED":
        profile_name = ("CALM", "MODERATE", "AGGRESSIVE")[driver_index % 3]
    if profile_name == "CUSTOM":
        if custom_profile is None:
            raise ValueError("CUSTOM profile requires custom_profile")
        target = getattr(custom_profile, "target_speed_kmh", None)
        acceleration = getattr(custom_profile, "acceleration_mps2", None)
        deceleration = getattr(custom_profile, "deceleration_mps2", None)
        variability = getattr(custom_profile, "speed_variability_kmh", 0.0)
        if target is None:
            raise ValueError("CUSTOM profile requires target_speed_kmh")
        return DrivingProfileParameters(
            "CUSTOM",
            target / 100.0,
            target / 100.0,
            acceleration if acceleration is not None else 0.5,
            deceleration if deceleration is not None else 0.8,
            variability if variability is not None else 0.0,
        )
    if profile_name not in PROFILE_PARAMETERS:
        raise ValueError(f"Unknown driving profile: {profile_name}")
    return PROFILE_PARAMETERS[profile_name]
