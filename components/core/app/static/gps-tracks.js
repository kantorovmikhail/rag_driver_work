document.addEventListener("DOMContentLoaded", () => {
  const section = document.querySelector("[data-test-id]");
  if (!section) return;

  const testId = section.dataset.testId;
  const driversSelect = section.querySelector("[data-gps-drivers]");
  const selectAllButton = section.querySelector("[data-gps-select-all]");
  const clearButton = section.querySelector("[data-gps-clear]");
  const rangeMode = section.querySelector("[data-gps-range-mode]");
  const dateField = section.querySelector("[data-gps-date-field]");
  const dateInput = section.querySelector("[data-gps-date]");
  const startField = section.querySelector("[data-gps-start-field]");
  const endField = section.querySelector("[data-gps-end-field]");
  const startInput = section.querySelector("[data-gps-start]");
  const endInput = section.querySelector("[data-gps-end]");
  const markersInput = section.querySelector("[data-gps-markers]");
  const applyButton = section.querySelector("[data-gps-apply]");
  const status = section.querySelector("[data-gps-status]");
  const map = section.querySelector("[data-gps-map]");
  const legend = section.querySelector("[data-gps-legend]");
  const statistics = section.querySelector("[data-gps-statistics]");
  const svgNamespace = "http://www.w3.org/2000/svg";
  const driversUrl = `/api/v1/tests/${encodeURIComponent(testId)}/gps/drivers`;
  let driverInfo = [];
  let datasetRevision = null;
  let requestController = null;
  let lastRequestKey = "";
  let lastData = null;
  let mapLayer = null;
  let zoom = 1;
  let panX = 0;
  let panY = 0;
  let dragOrigin = null;

  function setStatus(message, isError = false) {
    status.textContent = message;
    status.classList.toggle("gps-status-error", isError);
  }

  function formatTimestamp(value) {
    if (!value) return "—";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return value;
    return new Intl.DateTimeFormat(undefined, {
      year: "numeric",
      month: "short",
      day: "numeric",
      hour: "numeric",
      minute: "2-digit",
      timeZoneName: "short",
    }).format(date);
  }

  function localDateValue(date) {
    const year = date.getFullYear();
    const month = String(date.getMonth() + 1).padStart(2, "0");
    const day = String(date.getDate()).padStart(2, "0");
    return `${year}-${month}-${day}`;
  }

  function driverColor(driverId) {
    const index = driverInfo.findIndex((driver) => driver.id === driverId);
    const hue = ((Math.max(0, index) * 137.508) % 360).toFixed(1);
    return `hsl(${hue} 72% 38%)`;
  }

  function selectedDriverIds() {
    return [...driversSelect.selectedOptions].map((option) => option.value);
  }

  function driverLabel(driver) {
    const name = driver.display_name || driver.driver_display_name;
    return driver.driver_code && name
      ? `${driver.driver_code} — ${name}`
      : name || driver.driver_code || `Driver ${driver.id || driver.driver_id}`;
  }

  function updateRangeFields() {
    const mode = rangeMode.value;
    dateField.hidden = mode !== "date";
    startField.hidden = mode !== "custom";
    endField.hidden = mode !== "custom";
  }

  function timeFilter() {
    if (rangeMode.value === "all") return {startAt: null, endAt: null};
    if (rangeMode.value === "date") {
      if (!dateInput.value) throw new Error("Choose a historical date.");
      const start = new Date(`${dateInput.value}T00:00:00`);
      if (Number.isNaN(start.getTime())) throw new Error("The selected date is invalid.");
      const end = new Date(start);
      end.setDate(end.getDate() + 1);
      end.setMilliseconds(end.getMilliseconds() - 1);
      return {startAt: start.toISOString(), endAt: end.toISOString()};
    }
    if (!startInput.value || !endInput.value) {
      throw new Error("Enter both timestamps for a custom time range.");
    }
    const start = new Date(startInput.value);
    const end = new Date(endInput.value);
    if (Number.isNaN(start.getTime()) || Number.isNaN(end.getTime())) {
      throw new Error("The custom timestamps are invalid.");
    }
    if (end < start) throw new Error("End timestamp must not precede start timestamp.");
    return {startAt: start.toISOString(), endAt: end.toISOString()};
  }

  function updateTransform() {
    if (mapLayer) {
      mapLayer.setAttribute(
        "transform",
        `translate(${panX} ${panY}) translate(500 280) scale(${zoom}) translate(-500 -280)`,
      );
    }
  }

  function createSvgElement(name, attributes = {}) {
    const element = document.createElementNS(svgNamespace, name);
    for (const [key, value] of Object.entries(attributes)) {
      element.setAttribute(key, String(value));
    }
    return element;
  }

  function clearMap(message) {
    map.replaceChildren();
    mapLayer = null;
    zoom = 1;
    panX = 0;
    panY = 0;
    const placeholder = createSvgElement("text", {
      x: 500,
      y: 280,
      "text-anchor": "middle",
      class: "gps-map-placeholder",
    });
    placeholder.textContent = message;
    map.append(placeholder);
  }

  function drawTracks(data) {
    const visibleTracks = data.tracks.filter((track) => track.points.length);
    if (!visibleTracks.length) {
      clearMap("No GPS observations match this selection and time range");
      return;
    }

    const allPoints = visibleTracks.flatMap((track) => track.points);
    let minLatitude = Math.min(...allPoints.map((point) => point.latitude));
    let maxLatitude = Math.max(...allPoints.map((point) => point.latitude));
    let minLongitude = Math.min(...allPoints.map((point) => point.longitude));
    let maxLongitude = Math.max(...allPoints.map((point) => point.longitude));
    if (minLatitude === maxLatitude) {
      minLatitude -= 0.001;
      maxLatitude += 0.001;
    }
    if (minLongitude === maxLongitude) {
      minLongitude -= 0.001;
      maxLongitude += 0.001;
    }
    const latitudeSpan = maxLatitude - minLatitude;
    const longitudeSpan = maxLongitude - minLongitude;
    const padding = 44;
    const mapWidth = 1000 - padding * 2;
    const mapHeight = 560 - padding * 2;
    const scale = Math.min(mapWidth / longitudeSpan, mapHeight / latitudeSpan);
    const drawnWidth = longitudeSpan * scale;
    const drawnHeight = latitudeSpan * scale;
    const offsetX = padding + (mapWidth - drawnWidth) / 2;
    const offsetY = padding + (mapHeight - drawnHeight) / 2;
    const project = (point) => ({
      x: offsetX + (point.longitude - minLongitude) * scale,
      y: offsetY + (maxLatitude - point.latitude) * scale,
    });

    map.replaceChildren();
    map.append(createSvgElement("rect", {
      x: 0, y: 0, width: 1000, height: 560, class: "gps-map-background",
    }));
    mapLayer = createSvgElement("g", {"data-map-layer": ""});
    for (const track of visibleTracks) {
      const color = driverColor(track.driver_id);
      let segment = [];
      let previousAt = null;
      const segments = [];
      for (const point of track.points) {
        const currentAt = new Date(point.recorded_at).getTime();
        if (previousAt !== null
          && (currentAt - previousAt) / 1000 > data.gap_threshold_seconds) {
          if (segment.length) segments.push(segment);
          segment = [];
        }
        segment.push(project(point));
        previousAt = currentAt;
      }
      if (segment.length) segments.push(segment);

      for (const points of segments) {
        if (points.length < 2) continue;
        const line = createSvgElement("polyline", {
          points: points.map((point) => `${point.x},${point.y}`).join(" "),
          stroke: color,
          class: "gps-track-line",
        });
        mapLayer.append(line);
      }

      const first = project(track.points[0]);
      const last = project(track.points[track.points.length - 1]);
      mapLayer.append(createSvgElement("circle", {
        cx: first.x, cy: first.y, r: 7, fill: "#16a34a", class: "gps-track-endpoint",
        "aria-label": `${driverLabel(track)} start`,
      }));
      mapLayer.append(createSvgElement("circle", {
        cx: last.x, cy: last.y, r: 7, fill: "#dc2626", class: "gps-track-endpoint",
        "aria-label": `${driverLabel(track)} end`,
      }));

      if (markersInput.checked) {
        for (const point of track.points) {
          const position = project(point);
          mapLayer.append(createSvgElement("circle", {
            cx: position.x,
            cy: position.y,
            r: 2.5,
            fill: color,
            class: "gps-observation-marker",
          }));
        }
      }
    }
    map.append(mapLayer);
    updateTransform();
  }

  function renderLegend(tracks) {
    legend.replaceChildren();
    for (const track of tracks) {
      const item = document.createElement("span");
      item.className = "gps-legend-item";
      const swatch = document.createElement("span");
      swatch.className = "gps-legend-swatch";
      swatch.style.backgroundColor = driverColor(track.driver_id);
      swatch.setAttribute("aria-hidden", "true");
      const text = document.createElement("span");
      text.textContent = driverLabel(track);
      item.append(swatch, text);
      legend.append(item);
    }
  }

  function buildTrackUrl(driverIds, range) {
    const url = new URL(
      `/api/v1/tests/${encodeURIComponent(testId)}/gps/tracks`,
      window.location.origin,
    );
    for (const driverId of driverIds) url.searchParams.append("driver_id", driverId);
    url.searchParams.set("dataset_revision", String(datasetRevision));
    url.searchParams.set("max_points_per_driver", "1000");
    if (range.startAt) url.searchParams.set("start_at", range.startAt);
    if (range.endAt) url.searchParams.set("end_at", range.endAt);
    return url;
  }

  async function loadTracks() {
    const driverIds = selectedDriverIds();
    if (driverIds.length > 20) {
      setStatus("Select no more than 20 drivers at a time.", true);
      return;
    }
    if (!driverIds.length) {
      lastRequestKey = "";
      clearMap("Select one or more drivers to display GPS tracks");
      legend.replaceChildren();
      statistics.hidden = true;
      setStatus("Select one or more drivers.");
      return;
    }

    let range;
    try {
      range = timeFilter();
    } catch (error) {
      setStatus(error.message, true);
      return;
    }
    const requestUrl = buildTrackUrl(driverIds, range);
    const requestKey = requestUrl.toString();
    if (requestKey === lastRequestKey) return;
    lastRequestKey = requestKey;
    requestController?.abort();
    const controller = new AbortController();
    requestController = controller;
    applyButton.disabled = true;
    setStatus("Loading raw GPS observations…");
    try {
      const response = await fetch(requestUrl, {signal: controller.signal});
      const data = await response.json();
      if (!response.ok) {
        if (response.status === 409) {
          lastRequestKey = "";
          await loadDrivers();
          setStatus("The dataset changed. Driver selection and tracks were refreshed.");
          return;
        }
        throw new Error(data.message || data.detail || `GPS request failed (${response.status}).`);
      }
      lastData = data;
      drawTracks(data);
      renderLegend(data.tracks);
      section.querySelector("[data-gps-observation-count]").textContent =
        data.actual_observation_count.toLocaleString();
      section.querySelector("[data-gps-displayed-count]").textContent =
        data.displayed_point_count.toLocaleString();
      section.querySelector("[data-gps-selected-range]").textContent =
        range.startAt
          ? `${formatTimestamp(range.startAt)} — ${formatTimestamp(range.endAt)}`
          : "Entire dataset";
      statistics.hidden = false;
      const downsampled = data.actual_observation_count > data.displayed_point_count;
      setStatus(
        `${driverIds.length} driver(s) shown.${driverInfo.length > 20 ? " Selection is capped at 20 drivers." : ""} Gap breaks indicate intervals over 5 minutes; they do not prove GPS hardware failure.${downsampled ? " Points were deterministically downsampled." : ""}`,
      );
    } catch (error) {
      if (error.name !== "AbortError") {
        lastRequestKey = "";
        setStatus(
          `${error.message || "Could not load GPS observations."} Use Show tracks to retry.`,
          true,
        );
      }
    } finally {
      if (!controller.signal.aborted) applyButton.disabled = false;
    }
  }

  async function loadDrivers() {
    setStatus("Loading GPS drivers…");
    try {
      const response = await fetch(driversUrl);
      const data = await response.json();
      if (!response.ok) {
        throw new Error(data.message || `Could not load drivers (${response.status}).`);
      }
      driverInfo = data.drivers;
      datasetRevision = data.dataset_revision;
      section.querySelector("[data-gps-revision]").textContent =
        `Dataset revision ${datasetRevision}`;
      const first = data.observation_range.first_recorded_at;
      const last = data.observation_range.last_recorded_at;
      section.querySelector("[data-gps-dataset-range]").textContent = first && last
        ? `Actual dataset range: ${formatTimestamp(first)} — ${formatTimestamp(last)}`
        : "This test environment has no GPS observations yet.";
      driversSelect.replaceChildren();
      for (const driver of driverInfo) {
        const option = document.createElement("option");
        option.value = driver.id;
        option.textContent =
          `${driverLabel(driver)} (${driver.observation_count.toLocaleString()} observations)`;
        option.title = `${option.textContent} · UUID ${driver.id}`;
        driversSelect.append(option);
      }
      const hasDrivers = driverInfo.length > 0;
      driversSelect.disabled = !hasDrivers;
      selectAllButton.disabled = !hasDrivers;
      clearButton.disabled = !hasDrivers;
      applyButton.disabled = !hasDrivers;
      if (!hasDrivers) {
        clearMap("No generated drivers or observations in this test environment");
        legend.replaceChildren();
        statistics.hidden = true;
        setStatus("No generated drivers in this test environment.");
        return;
      }
      if (first) {
        dateInput.value = localDateValue(new Date(first));
      }
      for (const [index, option] of [...driversSelect.options].entries()) {
        option.selected = index === 0;
      }
      if (driverInfo.length > 20) {
        setStatus(`Selection is capped at 20 of ${driverInfo.length} drivers. Use Select all to display the first 20.`);
      }
      lastRequestKey = "";
      await loadTracks();
    } catch (error) {
      section.querySelector("[data-gps-dataset-range]").textContent =
        "Dataset time range unavailable. Reload this page to retry.";
      setStatus(
        `${error.message || "Could not load GPS drivers."} Reload this page to retry.`,
        true,
      );
    }
  }

  rangeMode.addEventListener("change", updateRangeFields);
  driversSelect.addEventListener("change", () => {
    lastRequestKey = "";
    loadTracks();
  });
  selectAllButton.addEventListener("click", () => {
    for (const option of driversSelect.options) {
      option.selected = false;
    }
    for (const option of [...driversSelect.options].slice(0, 20)) {
      option.selected = true;
    }
    lastRequestKey = "";
    loadTracks();
  });
  clearButton.addEventListener("click", () => {
    for (const option of driversSelect.options) option.selected = false;
    lastRequestKey = "";
    loadTracks();
  });
  applyButton.addEventListener("click", () => {
    lastRequestKey = "";
    loadTracks();
  });
  markersInput.addEventListener("change", () => {
    if (lastData) drawTracks(lastData);
  });
  dateInput.addEventListener("change", () => {
    if (rangeMode.value === "date") {
      lastRequestKey = "";
      loadTracks();
    }
  });
  startInput.addEventListener("change", () => {
    if (rangeMode.value === "custom") {
      lastRequestKey = "";
      loadTracks();
    }
  });
  endInput.addEventListener("change", () => {
    if (rangeMode.value === "custom") {
      lastRequestKey = "";
      loadTracks();
    }
  });
  section.querySelector("[data-gps-zoom-in]").addEventListener("click", () => {
    zoom = Math.min(zoom * 1.5, 12);
    updateTransform();
  });
  section.querySelector("[data-gps-zoom-out]").addEventListener("click", () => {
    zoom = Math.max(zoom / 1.5, 1);
    updateTransform();
  });
  section.querySelector("[data-gps-reset-view]").addEventListener("click", () => {
    zoom = 1;
    panX = 0;
    panY = 0;
    updateTransform();
  });
  map.addEventListener("pointerdown", (event) => {
    if (!mapLayer) return;
    dragOrigin = {x: event.clientX, y: event.clientY, panX, panY};
    map.setPointerCapture(event.pointerId);
  });
  map.addEventListener("pointermove", (event) => {
    if (!dragOrigin) return;
    const bounds = map.getBoundingClientRect();
    panX = dragOrigin.panX + (event.clientX - dragOrigin.x) * (1000 / bounds.width);
    panY = dragOrigin.panY + (event.clientY - dragOrigin.y) * (560 / bounds.height);
    updateTransform();
  });
  map.addEventListener("pointerup", () => { dragOrigin = null; });
  map.addEventListener("pointercancel", () => { dragOrigin = null; });
  map.addEventListener("keydown", (event) => {
    const movement = event.shiftKey ? 40 : 20;
    if (event.key === "ArrowLeft") panX += movement;
    else if (event.key === "ArrowRight") panX -= movement;
    else if (event.key === "ArrowUp") panY += movement;
    else if (event.key === "ArrowDown") panY -= movement;
    else return;
    event.preventDefault();
    updateTransform();
  });

  updateRangeFields();
  loadDrivers();
});
