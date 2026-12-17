// A review link only unlocks the lab tab. Simulation sends no requests.
const practice = document.body.dataset.practice === "1";
const scopeMode = !practice && document.body.dataset.scope === "1";
const sessionName = "liquid.unloadedR4";
let reviewKey = null;
if (!practice && window.location.search === "?review=1") {
  const incoming = /^#r4=([a-f0-9]{64})$/.exec(window.location.hash || "")?.[1];
  if (incoming) {
    window.history.replaceState(null, "", window.location.pathname + "?review=1");
    reviewKey = incoming;
    try { sessionStorage.setItem(sessionName, incoming); } catch {}
  } else {
    try { reviewKey = sessionStorage.getItem(sessionName); } catch {}
  }
}
if (practice) {
  try {
    if (sessionStorage.getItem(sessionName) && document.getElementById("labLink"))
      document.getElementById("labLink").href = "?review=1";
  } catch {}
}

// The Lab slider has no station binding. Only the Simulation link receives it.
function bindDutyPreview(slider, label, detail, link) {
  function preview() {
    const duty = Number(slider.value);
    if (!Number.isInteger(duty) || duty < 0 || duty > 100) return;
    label.textContent = duty + "%";
    detail.textContent = duty
      ? "Select Simulation to try " + duty + "% on the virtual belt."
      : "Choose a percentage to try in Simulation.";
    link.href = "?mode=simulation" + (duty ? "&speed=" + duty : "");
  }
  slider.value = "0";
  preview();
  slider.addEventListener("input", preview);
  slider.disabled = false;
}
if (!practice && !scopeMode && document.body.dataset.stationMode === "real") {
  const link = document.getElementById("practiceLink");
  const detail = document.getElementById("previewDetail");
  if (detail && link) bindDutyPreview(document.getElementById("speed"),
    document.getElementById("speedValue"), detail, link);
}

const state = {
  scope: null,
  r4Review: null,
  cycle: null,
  conveyorRunning: false,
  stopperEngaged: false,
  sensor1Detected: false,
  sensor2Detected: false,
  realMode: document.body.dataset.stationMode === "real",
  commandsEnabled: false,
  sending: false,
  online: false,
  optaAvailable: false,
};


const elements = {
  conveyorVisual: document.getElementById("conveyorVisual"),
  stopperVisual: document.getElementById("stopperVisual"),

  conveyorSceneState: document.getElementById("conveyorSceneState"),
  conveyorSceneDot: document.getElementById("conveyorSceneDot"),

  conveyorControlState: document.getElementById("conveyorControlState"),
  stopperControlState: document.getElementById("stopperControlState"),

  conveyorStatus: document.getElementById("conveyorStatus"),
  stopperStatus: document.getElementById("stopperStatus"),

  sensor1SceneState: document.getElementById("sensor1SceneState"),
  sensor2SceneState: document.getElementById("sensor2SceneState"),

  sensor1Status: document.getElementById("sensor1Status"),
  sensor2Status: document.getElementById("sensor2Status"),

  startConveyorButton: document.getElementById("startConveyorButton"),
  stopConveyorButton: document.getElementById("stopConveyorButton"),

  engageStopperButton: document.getElementById("engageStopperButton"),
  releaseStopperButton: document.getElementById("releaseStopperButton"),

  clearEventsButton: document.getElementById("clearEventsButton"),

  eventList: document.getElementById("eventList"),
};


// ==========================================================
// API COMMUNICATION
// ==========================================================

async function request(url, options = {}) {
  if (practice) throw new Error("Local simulation has no hardware API");
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 3000);
  try {
    const response = await fetch(
      window.location.pathname.replace(/\/playground\/?$/, "") + url,
      {
        headers: {
          ...(reviewKey ? { "X-R4-Review": reviewKey, "X-R4-Cycle": state.cycle || "" } : {}),
          ...(options.json ? {"Content-Type": "application/json"} : {}),
        },
        body: options.json ? JSON.stringify(options.json) : undefined,
        method: options.method || "GET",
        cache: "no-store",
        signal: controller.signal,
      }
    );
    if (!response.ok) throw new Error(`Request failed: ${response.status}`);
    return await response.json();
  } finally {
    clearTimeout(timer);
  }
}


// ==========================================================
// EQUIPMENT AVAILABILITY AND UNKNOWN STATES
// ==========================================================

// The web API may remain available even when the physical
// OPTA controller becomes disconnected.
//
// Previously received sensor and relay values must not be
// presented as current hardware readings during an outage.
//
// This is a dashboard-level precaution, not a hardware
// safety mechanism.

function markHardwareUnknown() {
  const ids = [
    "sensor1SceneState",
    "sensor2SceneState",
    "sensor1Status",
    "sensor2Status",
    "conveyorSceneState",
    "conveyorControlState",
    "conveyorStatus",
    "stopperControlState",
    "stopperStatus",
    "stopperSceneState",
  ];

  for (const id of ids) {
    document.getElementById(id).textContent = "Unknown";
  }

  // Stop displaying inferred equipment activity.
  // This does not operate or stop the physical hardware.
  elements.conveyorVisual.classList.remove("is-running");
  elements.stopperVisual.classList.remove("is-engaged");
  elements.conveyorSceneDot.classList.remove("active");
}


function updateControls() {
  const connected = state.online && (!state.realMode || state.optaAvailable);
  const blocked = !connected || !state.commandsEnabled || state.sending;
  for (const button of [
    elements.startConveyorButton, elements.stopConveyorButton,
    elements.engageStopperButton, elements.releaseStopperButton,
  ]) button.disabled = blocked;

  if (state.r4Review) {
    elements.startConveyorButton.disabled = elements.stopConveyorButton.disabled = true;
    elements.engageStopperButton.disabled = !connected || state.sending ||
      state.r4Review !== "ready" || state.conveyorRunning || state.stopperEngaged;
    elements.releaseStopperButton.disabled = !connected || state.sending ||
      state.r4Review !== "engaged";
  }

  if (scopeMode) {
    const slider = document.getElementById("speed");
    const scope = connected && reviewKey ? state.scope : null;
    const ready = Boolean(scope?.ticket && scope.duty === 0);
    slider.disabled = !ready || state.sending;
    elements.startConveyorButton.disabled = slider.disabled || Number(slider.value) < 1;
    elements.stopConveyorButton.disabled = !reviewKey;
    elements.engageStopperButton.disabled = elements.releaseStopperButton.disabled = true;
    document.getElementById("scopeStatus").textContent = scope?.duty == null
      ? "PWM status unknown." : "OPTA reported duty " + scope.duty + "%. Motion unverified.";
    document.getElementById("stationNotice").textContent =
      "Isolated scope test only. Keep the driver, motor and stopper disconnected.";
    return;
  }
  const switcher = document.getElementById("practiceLink");
  if (switcher) switcher.inert = state.sending || ["engaged", "releasing"].includes(state.r4Review);
  const notice = document.getElementById("stationNotice");
  if (!notice || !state.realMode) return;
  if (!connected) {
    notice.textContent = "No live OPTA data. Equipment may still move. Keep clear and follow the lab shutdown procedure.";
  } else {
    if (state.r4Review) {
      const messages = {
        ready: "Unloaded R4 ready. Keep both loads isolated. Engage, check the indicator, then Release.",
        engaged: "Click Release now. The server attempts release after 5 seconds. R4 can remain on if the connection fails.",
        releasing: "Waiting for R4 off. Check the indicator before the next cycle.",

        unknown: "R4 state unknown. Keep both loads isolated. Do not repeat the test.",
      };
      notice.textContent = messages[state.r4Review] || "Check closed.";
      return;
    }
    if (reviewKey) {
      notice.textContent = "R4 session closed. Monitoring only.";
      return;
    }
    notice.textContent = (state.commandsEnabled ? "" : "Monitoring only. ") +
      "R2 and R4 show reported relay states. Physical movement and position are unverified.";
  }
}

function applyServerState(serverState) {
  // An incomplete real response must never switch this page into simulation.
  const mode = document.body.dataset.stationMode;
  if (!["simulation", "real"].includes(mode) || serverState.station_mode !== mode) {
    throw new Error("Station mode mismatch. Reload the page.");
  }
  const availability = String(serverState.opta_availability ?? "UNKNOWN").trim().toUpperCase();
  const valid = ["sensor1_detected", "sensor2_detected", "conveyor_running", "stopper_engaged"]
    .every(key => typeof serverState[key] === "boolean");
  if ((!state.realMode || availability === "AVAILABLE") && !valid) {
    throw new Error("Incomplete station readings");
  }
  state.optaAvailable = availability === "AVAILABLE";
  state.scope = scopeMode && reviewKey ? serverState.scope : null;
  state.cycle = serverState.r4_cycle || null;
  state.r4Review = state.realMode && reviewKey ? serverState.r4_review : null;
  state.commandsEnabled = !reviewKey && serverState.commands_enabled === true;
  state.online = true;

  document.getElementById("optaAvailability").textContent =
    !state.realMode
      ? "Simulation"
      : availability === "AVAILABLE"
        ? "Available"
        : availability === "UNAVAILABLE"
          ? "Unavailable"
          : "Unknown";

  document.getElementById("optaHealthDot").style.background =
    !state.realMode
      ? "#f59e0b"
      : availability === "AVAILABLE"
        ? "#10b981"
        : availability === "UNAVAILABLE"
          ? "#ef4444"
          : "#f59e0b";

  if (state.realMode && !state.optaAvailable) {
    markHardwareUnknown();
    updateControls();
    return;
  }

  state.conveyorRunning = serverState.conveyor_running;
  state.stopperEngaged = serverState.stopper_engaged;
  state.sensor1Detected = serverState.sensor1_detected;
  state.sensor2Detected = serverState.sensor2_detected;

  renderState();

  updateControls();
}


// ==========================================================
// RENDER STATION STATE
// ==========================================================

function renderState() {
  const conveyorText = state.realMode
    ? (state.conveyorRunning ? "R2 on" : "R2 off")
    : (state.conveyorRunning ? "Running" : "Stopped");

  const stopperText = state.realMode
    ? (state.stopperEngaged ? "R4 on" : "R4 off")
    : (state.stopperEngaged ? "Engaged" : "Released");

  const sensor1Text = state.sensor1Detected
    ? "Detected"
    : "Clear";

  const sensor2Text = state.sensor2Detected
    ? "Detected"
    : "Clear";

  elements.conveyorSceneState.textContent = conveyorText;
  elements.conveyorControlState.textContent = conveyorText;
  elements.conveyorStatus.textContent = conveyorText;

  elements.stopperControlState.textContent = stopperText;
  elements.stopperStatus.textContent = stopperText;

  document.getElementById("stopperSceneState").textContent =
    stopperText;

  elements.sensor1SceneState.textContent = sensor1Text;
  elements.sensor2SceneState.textContent = sensor2Text;

  elements.sensor1Status.textContent = sensor1Text;
  elements.sensor2Status.textContent = sensor2Text;

  elements.conveyorVisual.classList.toggle(
    "is-running",
    !state.realMode && state.conveyorRunning
  );

  elements.stopperVisual.classList.toggle(
    "is-engaged",
    !state.realMode && state.stopperEngaged
  );

  elements.conveyorSceneDot.classList.toggle(
    "active",
    !state.realMode && state.conveyorRunning
  );
}


// ==========================================================
// EVENT TIMELINE
// ==========================================================

function currentTime() {
  return new Date().toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}


function addEvent(title, description) {
  const event = document.createElement("div");

  event.className = "event-item event-item-new";

  event.innerHTML = `
    <span class="event-time">
      ${currentTime()}
    </span>

    <div class="event-track">
      <span></span>
    </div>

    <div class="event-message">
      <strong>${title}</strong>
      <span>${description}</span>
    </div>
  `;

  elements.eventList.prepend(event);
}


// ==========================================================
// COMMANDS
// The only source of displayed real readings is the GET poll. A POST
// response (even a successful one) never changes a real relay indicator.
async function sendCommand(button, path, label) {
  if (state.sending || button.disabled) return;
  if (practice) {
    practiceCommand(path, label);
    return;
  }
  state.sending = true;
  updateControls();
  try {
    await request("/api/playground/" + path, { method: "POST" });
    if (state.realMode) {
      if (state.r4Review) {
        state.r4Review = path === "stopper/engage" ? "engaged" : "releasing";
        void refreshLiveState();
      }
      addEvent(label + " request submitted", "Physical operation not independently verified.");
    } else {
      addEvent(label, "Simulation command accepted.");
    }
  } catch (error) {
    updateApiStatus(false);
    addEvent(label + " unconfirmed", "No confirmation. Check station status before taking further action.");
  } finally {
    state.sending = false;
    updateControls();
  }
}

if (scopeMode) {
  const slider = document.getElementById("speed");
  slider.addEventListener("input", () => {
    document.getElementById("speedValue").textContent = slider.value + "%";
    updateControls();
  });
}

async function sendScope(stop) {
  const duty = stop ? 0 : Number(document.getElementById("speed").value);
  if (!reviewKey || (!stop && (elements.startConveyorButton.disabled || !state.scope?.ticket))) return;
  const ticket = state.scope?.ticket || 0;
  state.sending = true;
  state.scope = null;
  updateControls();
  try {
    await request("/api/playground/conveyor/scope", {method: "POST", json: {ticket, duty}});
    addEvent(stop ? "PWM stop requested" : "PWM pulse requested", "Check the scope trace.");
  } catch {
    addEvent("PWM request unconfirmed", "Check the scope trace. No automatic retry.");
  } finally {
    state.sending = false;
    updateControls();
  }
}

function startConveyor() {
  if (scopeMode) return sendScope(false);
  return sendCommand(elements.startConveyorButton, "conveyor/start", "Conveyor start");
}

function stopConveyor() {
  if (scopeMode) return sendScope(true);
  return sendCommand(elements.stopConveyorButton, "conveyor/stop", "Conveyor stop");
}

function engageStopper() {
  return sendCommand(elements.engageStopperButton, "stopper/engage", "Stopper engage");
}

function releaseStopper() {
  return sendCommand(elements.releaseStopperButton, "stopper/release", "Stopper release");
}

// ==========================================================
// API HEALTH AND CONTROLLER AVAILABILITY
// ==========================================================

function updateApiStatus(online) {
  const status = online
    ? "API Responding"
    : "API Unavailable";

  document.getElementById("connectionLabel").textContent =
    status;

  document.getElementById("appApiStatus").textContent =
    status;

  document.getElementById("liveStatusLabel").textContent =
    online ? "Polling Active" : "Data Unavailable";

  for (const id of ["connectionDot", "liveStatusDot"]) {
    document.getElementById(id).style.background =
      online ? "#34d399" : "#ef4444";
  }

  state.online = online;
  updateControls();

  if (!online) {
    document.getElementById("optaAvailability").textContent =
      "Unknown";

    document.getElementById("optaHealthDot").style.background =
      "#f59e0b";

    // The API is no longer supplying fresh readings.
    // Do not continue displaying cached equipment states.
    markHardwareUnknown();
  }
}


// ==========================================================
// USER INTERACTIONS
// ==========================================================

elements.startConveyorButton.addEventListener(
  "click",
  startConveyor
);

elements.stopConveyorButton.addEventListener(
  "click",
  stopConveyor
);

elements.engageStopperButton.addEventListener(
  "click",
  engageStopper
);

elements.releaseStopperButton.addEventListener(
  "click",
  releaseStopper
);

elements.clearEventsButton.addEventListener(
  "click",
  () => {
    elements.eventList.innerHTML = "";
  }
);


// ==========================================================
// LIVE STATE POLLING
// ==========================================================

// Prevent overlapping state-poll requests.
// The polling interval is for dashboard updates,
// not precise industrial timing measurements.

let statePollInFlight = false;

async function refreshLiveState() {
  if (statePollInFlight) {
    return;
  }

  statePollInFlight = true;

  try {
    const serverState = await request(
      "/api/playground/state"
    );

    applyServerState(serverState);
    updateApiStatus(true);
  } catch (error) {
    console.error("Live state refresh failed:", error);
    updateApiStatus(false);
  } finally {
    statePollInFlight = false;
  }
}


// ==========================================================
// APPLICATION STARTUP
// ==========================================================

updateControls();
if (!practice) {
  refreshLiveState();
  setInterval(refreshLiveState, 500);
}
