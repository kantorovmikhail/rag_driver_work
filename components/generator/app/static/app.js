const ASSIGNABLE_PROFILES = ["CALM", "MODERATE", "AGGRESSIVE", "MIXED", "CUSTOM"];
const RANDOMIZABLE_PROFILES = ["CALM", "MODERATE", "AGGRESSIVE"];

function profileLabel(profile) {
  return profile.charAt(0) + profile.slice(1).toLowerCase();
}

function seededRandom(seed) {
  let state = 2166136261;
  for (const character of String(seed)) {
    state = Math.imul(state ^ character.charCodeAt(0), 16777619);
  }
  return () => {
    state = (state + 0x6d2b79f5) | 0;
    let value = state;
    value = Math.imul(value ^ (value >>> 15), value | 1);
    value ^= value + Math.imul(value ^ (value >>> 7), value | 61);
    return ((value ^ (value >>> 14)) >>> 0) / 4294967296;
  };
}

function randomDriverProfiles(
  seed,
  count,
  weights = {CALM: 30, MODERATE: 50, AGGRESSIVE: 20}
) {
  const total = RANDOMIZABLE_PROFILES.reduce((sum, profile) => sum + weights[profile], 0);
  if (total !== 100) throw new Error("Random profile probabilities must total 100 percent");
  const random = seededRandom(seed);
  return Array.from({length: count}, () => {
    let draw = random() * total;
    for (const profile of RANDOMIZABLE_PROFILES) {
      draw -= weights[profile];
      if (draw < 0) return profile;
    }
    return RANDOMIZABLE_PROFILES[RANDOMIZABLE_PROFILES.length - 1];
  });
}

document.addEventListener("DOMContentLoaded", () => {
  const startButton = document.querySelector("#start-button");
  const form = document.querySelector("#generation-form");
  if (!startButton || !form) return;

  const profileAssignment = form.querySelector("#profile_assignment");
  const driverCount = form.elements.driver_count;
  const randomSeed = form.elements.random_seed;
  const profileControls = form.querySelector("#driver-profile-controls");
  const probabilityControls = form.querySelector("#random-profile-probabilities");
  const probabilityTotal = form.querySelector("#profile-probability-total");
  const customProfileControls = form.querySelector("#custom-profile-controls");
  const individualProfiles = new Map();

  function randomProfileWeights() {
    return {
      CALM: Number(form.elements.profile_probability_calm.value),
      MODERATE: Number(form.elements.profile_probability_moderate.value),
      AGGRESSIVE: Number(form.elements.profile_probability_aggressive.value)
    };
  }

  function renderDriverProfiles() {
    const mode = profileAssignment.value;
    probabilityControls.hidden = mode !== "random";
    const hasCustomDriver = form.elements.driving_profile.value === "CUSTOM"
      || [...individualProfiles.values()].includes("CUSTOM")
      || [...profileControls.querySelectorAll("select[data-driver-index]")]
        .some((select) => select.value === "CUSTOM");
    customProfileControls.hidden = !hasCustomDriver;
    const weights = randomProfileWeights();
    const weightsTotal = Object.values(weights).reduce((sum, weight) => sum + weight, 0);
    probabilityTotal.textContent = `Total: ${weightsTotal}%`;
    probabilityTotal.setAttribute("aria-invalid", String(weightsTotal !== 100));
    for (const select of profileControls.querySelectorAll("select[data-driver-index]")) {
      individualProfiles.set(Number(select.dataset.driverIndex), select.value);
    }
    profileControls.replaceChildren();
    profileControls.hidden = mode === "uniform";
    if (mode === "uniform") return;

    const count = Number(driverCount.value);
    if (!Number.isInteger(count) || count < 1 || count > 100) {
      profileControls.textContent = "Enter a driver count from 1 to 100.";
      return;
    }

    if (mode === "random") {
      if (weightsTotal !== 100) {
        profileControls.textContent = "Random profile probabilities must total 100%.";
        profileControls.hidden = false;
        return;
      }
      const seed = Number(randomSeed.value);
      if (!Number.isSafeInteger(seed) || seed < 0) {
        profileControls.textContent = "Enter a valid non-negative seed to preview assignments.";
        return;
      }
      const assignments = randomDriverProfiles(seed, count, weights);
      const heading = document.createElement("strong");
      heading.textContent = "Seeded profile assignments";
      const list = document.createElement("ul");
      assignments.forEach((profile, index) => {
        const item = document.createElement("li");
        item.textContent = `Driver ${index + 1}: ${profileLabel(profile)}`;
        list.append(item);
      });
      profileControls.append(heading, list);
      return;
    }

    const defaultProfile = form.elements.driving_profile.value;
    for (let index = 0; index < count; index += 1) {
      const label = document.createElement("label");
      label.textContent = `Driver ${index + 1} profile`;
      const select = document.createElement("select");
      select.dataset.driverIndex = String(index);
      for (const profile of ASSIGNABLE_PROFILES) {
        const option = document.createElement("option");
        option.value = profile;
        option.textContent = profileLabel(profile);
        select.append(option);
      }
      select.value = individualProfiles.get(index)
        || (ASSIGNABLE_PROFILES.includes(defaultProfile) ? defaultProfile : "MODERATE");
      individualProfiles.set(index, select.value);
      label.append(select);
      profileControls.append(label);
    }
  }

  function selectedDriverOverrides() {
    const mode = profileAssignment.value;
    if (mode === "uniform") return [];
    if (mode === "random") {
      return randomDriverProfiles(
        Number(randomSeed.value),
        Number(driverCount.value),
        randomProfileWeights()
      )
        .map((profile, driver_index) => ({driver_index, driving_profile: profile}));
    }
    return [...profileControls.querySelectorAll("select[data-driver-index]")].map(
      (select) => ({
        driver_index: Number(select.dataset.driverIndex),
        driving_profile: select.value
      })
    );
  }

  profileAssignment.addEventListener("change", renderDriverProfiles);
  driverCount.addEventListener("input", renderDriverProfiles);
  randomSeed.addEventListener("input", renderDriverProfiles);
  for (const field of probabilityControls.querySelectorAll("input")) {
    field.addEventListener("input", renderDriverProfiles);
  }
  form.elements.driving_profile.addEventListener("change", renderDriverProfiles);
  profileControls.addEventListener("change", (event) => {
    if (event.target.matches("select[data-driver-index]")) {
      individualProfiles.set(
        Number(event.target.dataset.driverIndex),
        event.target.value
      );
      renderDriverProfiles();
    }
  });
  document.querySelector("#generate-seed").addEventListener("click", () => {
    const words = new Uint32Array(2);
    crypto.getRandomValues(words);
    randomSeed.value = String((words[0] & 0x001fffff) * 0x100000000 + words[1]);
    randomSeed.dispatchEvent(new Event("input", {bubbles: true}));
  });
  renderDriverProfiles();

  startButton.addEventListener("click", async () => {
    if (!form.reportValidity()) return;
    const data = new FormData(form);
    const seed = Number(data.get("random_seed"));
    if (!Number.isSafeInteger(seed) || seed < 0) {
      document.querySelector("#start-error").textContent =
        "Random seed must be a non-negative safe integer.";
      return;
    }
    const weights = randomProfileWeights();
    if (profileAssignment.value === "random"
      && Object.values(weights).reduce((sum, weight) => sum + weight, 0) !== 100) {
      document.querySelector("#start-error").textContent =
        "Random profile probabilities must total 100%.";
      return;
    }
    const startAt = data.get("start_at");
    const isoStart = startAt ? new Date(startAt).toISOString() : null;
    const driverOverrides = selectedDriverOverrides();
    const hasCustomDriver = data.get("driving_profile") === "CUSTOM"
      || driverOverrides.some((override) => override.driving_profile === "CUSTOM");
    const generation = {
      target_test_id: data.get("target_test_id"),
      start_at: isoStart,
      timezone: "Asia/Almaty",
      driver_count: Number(data.get("driver_count")),
      gps_sampling_interval_seconds: Number(data.get("gps_sampling_interval_seconds")),
      route: {type: "PREDEFINED", route_id: data.get("route_id"), waypoints: []},
      driving_profile: data.get("driving_profile"),
      custom_profile: hasCustomDriver ? {
        target_speed_kmh: Number(data.get("custom_target_speed_kmh")),
        acceleration_mps2: Number(data.get("custom_acceleration_mps2")),
        deceleration_mps2: Number(data.get("custom_deceleration_mps2")),
        speed_variability_kmh: Number(data.get("custom_speed_variability_kmh")),
        speeding_frequency_per_driving_hour: Number(
          data.get("custom_speeding_frequency_per_driving_hour")
        )
      } : null,
      driving_rest_policy: {
        max_continuous_driving_minutes: 270,
        minimum_break_minutes: 45,
        split_break_15_plus_30_minutes: false,
        standard_daily_driving_minutes: 540,
        extended_daily_driving_minutes: 600,
        max_extended_days_per_week: 2,
        weekly_driving_minutes: 3360,
        two_week_driving_minutes: 5400,
        regular_daily_rest_minutes: 660,
        split_daily_rest_180_plus_540_minutes: false,
        regular_weekly_rest_minutes: 2700,
        allow_reduced_weekly_rest: false,
        reduced_weekly_rest_minutes: 1440
      },
      speed_limits: {motorway_kmh: 90, divided_road_kmh: 80, other_road_kmh: 70, urban_kmh: 50},
      gps_failures: {frequency_per_driving_hour: 0, duration_seconds_min: 300, duration_seconds_max: 900},
      speeding: {frequency_per_driving_hour: 0, duration_seconds_min: 300, duration_seconds_max: 900, magnitude_kmh: 10},
      positioning_error: {
        horizontal_error_meters: Number(data.get("horizontal_error_meters")),
        include_stationary_variation: true
      },
      random_seed: seed,
      profile_assignment: {
        mode: {uniform: "UNIFORM", individual: "INDIVIDUAL", random: "RANDOM"}[
          profileAssignment.value
        ],
        probabilities_percent: {
          calm: weights.CALM,
          moderate: weights.MODERATE,
          aggressive: weights.AGGRESSIVE
        }
      },
      finish_condition: {type: "END_OF_ROUTE"},
      generation_mode: data.get("generation_mode"),
      driver_overrides: driverOverrides
    };
    const truck = {
      gross_vehicle_weight_tonnes: Number(data.get("gross_vehicle_weight_tonnes")),
      height_meters: Number(data.get("height_meters")),
      width_meters: Number(data.get("width_meters")),
      length_meters: Number(data.get("length_meters")),
      axle_load_tonnes: Number(data.get("axle_load_tonnes"))
    };
    if (generation.generation_mode === "REPLACE") {
      if (!window.confirm("Replace the active source dataset? This is an explicit REPLACE publication.")) return;
    }
    startButton.disabled = true;
    const errorNode = document.querySelector("#start-error");
    errorNode.textContent = "";
    const requestId = crypto.randomUUID();
    try {
      const validation = await fetch("/api/v1/configuration/validate", {
        method: "POST",
        headers: {"Content-Type": "application/json", "X-Request-ID": requestId},
        body: JSON.stringify({...generation, _truck: truck})
      });
      if (!validation.ok) {
        const body = await validation.json();
        errorNode.textContent = body.detail?.message || "Configuration validation failed";
        return;
      }
      const response = await fetch("/api/v1/generation/jobs", {
        method: "POST",
        headers: {"Content-Type": "application/json", "X-Request-ID": requestId},
        body: JSON.stringify({generation, truck})
      });
      if (!response.ok) {
        const body = await response.json();
        errorNode.textContent = body.detail?.message || "Could not start generation";
        return;
      }
      const job = await response.json();
      window.location.href = "/generation/" + job.id;
    } finally {
      startButton.disabled = false;
    }
  });
});
