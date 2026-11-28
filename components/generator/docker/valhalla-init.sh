#!/bin/bash
set -euo pipefail

MAP_DIR=/data/map
TILE_DIR=/data/valhalla_tiles
PBF_PATH="${MAP_DIR}/kazakhstan.osm.pbf"
CHECKSUM_PATH="${MAP_DIR}/kazakhstan.sha256"
DOWNLOAD_URL="${ROUTING_MAP_URL:-https://download.geofabrik.de/asia/kazakhstan/kazakhstan-latest.osm.pbf}"
CONFIG_PATH="${MAP_DIR}/valhalla.json"
TILE_CONCURRENCY="${ROUTING_TILE_CONCURRENCY:-4}"

mkdir -p "${MAP_DIR}" "${TILE_DIR}"

download_required=false
if [ ! -f "${PBF_PATH}" ] || [ ! -f "${CHECKSUM_PATH}" ]; then
  download_required=true
fi

if [ "${download_required}" = true ]; then
  echo "Downloading OSM map data from ${DOWNLOAD_URL}"
  curl -fL --retry 5 --retry-delay 2 --output "${PBF_PATH}.partial" "${DOWNLOAD_URL}"
  sha256sum "${PBF_PATH}.partial" | awk '{print $1}' > "${CHECKSUM_PATH}.partial"
  mv "${PBF_PATH}.partial" "${PBF_PATH}"
  mv "${CHECKSUM_PATH}.partial" "${CHECKSUM_PATH}"
  rm -f "${TILE_DIR}/graph-checksum"
fi

PBF_CHECKSUM="$(cat "${CHECKSUM_PATH}")"
if [ ! -f "${TILE_DIR}/graph-checksum" ] || [ "$(cat "${TILE_DIR}/graph-checksum")" != "${PBF_CHECKSUM}" ]; then
  echo "Building Valhalla routing graph"
  rm -rf "${TILE_DIR:?}"/*
  valhalla_build_config \
    --mjolnir-tile-dir "${TILE_DIR}" \
    --mjolnir-tile-extract '' \
    --mjolnir-traffic-extract '' \
    --mjolnir-concurrency "${TILE_CONCURRENCY}" \
    > "${CONFIG_PATH}"
  valhalla_build_tiles -c "${CONFIG_PATH}" -j "${TILE_CONCURRENCY}" "${PBF_PATH}"
  printf '%s\n' "${PBF_CHECKSUM}" > "${TILE_DIR}/graph-checksum"
else
  echo "Reusing existing Valhalla routing graph"
  valhalla_build_config \
    --mjolnir-tile-dir "${TILE_DIR}" \
    --mjolnir-tile-extract '' \
    --mjolnir-traffic-extract '' \
    --mjolnir-concurrency "${TILE_CONCURRENCY}" \
    > "${CONFIG_PATH}"
fi

exec valhalla_service "${CONFIG_PATH}" 1
