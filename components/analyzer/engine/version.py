ANALYZER_VERSION = "0.2.0"
CONFIGURATION_SCHEMA_VERSION = "1.0.0"
EVENT_SCHEMA_VERSION = "1.0.0"
SAMPLING_ESTIMATOR_ID = "median-positive-observation-interval"
SAMPLING_ESTIMATOR_VERSION = "1.0.0"
GAP_DETECTOR_ID = "minimum-or-median-multiplier-gap"
GAP_DETECTOR_VERSION = "1.0.0"
OUTLIER_DETECTOR_ID = "isolated-return-coordinate-outlier"
OUTLIER_DETECTOR_VERSION = "1.0.0"
STOP_DETECTOR_ID = "fixed-anchor-radius-stop"
STOP_DETECTOR_VERSION = "1.0.0"
MOVEMENT_DETECTOR_ID = "minimum-speed-contiguous-movement"
MOVEMENT_DETECTOR_VERSION = "1.1.0"

DETECTOR_VERSIONS = {
    "sampling": {"id": SAMPLING_ESTIMATOR_ID, "version": SAMPLING_ESTIMATOR_VERSION},
    "gap": {"id": GAP_DETECTOR_ID, "version": GAP_DETECTOR_VERSION},
    "outlier": {"id": OUTLIER_DETECTOR_ID, "version": OUTLIER_DETECTOR_VERSION},
    "stop": {"id": STOP_DETECTOR_ID, "version": STOP_DETECTOR_VERSION},
    "movement": {"id": MOVEMENT_DETECTOR_ID, "version": MOVEMENT_DETECTOR_VERSION},
}
