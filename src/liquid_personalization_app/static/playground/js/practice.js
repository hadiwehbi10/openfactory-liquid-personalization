// Per-tab bottle model. No server-side station or hardware calls.
const bottle = document.getElementById("bottleVisual");
const speed = document.getElementById("speed");
const run = document.getElementById("runSequenceButton");
let sequence = false;
let hold = 0;
let x = 91;
let last = performance.now();
let positions = [];

function locateSensors() {
  const belt = elements.conveyorVisual.getBoundingClientRect();
  positions = [1, 2].map(i => {
    const lens = document.querySelector("#sensor" + i + "Visual .sensor-lens").getBoundingClientRect();
    return 100 * (lens.left + lens.width / 2 - belt.left) / belt.width;
  });
}

function setSpeed() {
  document.getElementById("speedValue").textContent = speed.value + "%";
  elements.conveyorVisual.style.setProperty("--cycle", (32 / Number(speed.value)) + "s");
}

function showPracticeState() {
  [1, 2].forEach((id, index) => {
    const detected = Math.abs(x - positions[index]) < 3;
    const key = "sensor" + id + "Detected";
    if (state[key] !== detected) {
      state[key] = detected;
      document.getElementById("sensor" + id + "Visual").classList.toggle("detecting", detected);
      addEvent("Sensor " + id, detected ? "Bottle detected" : "Clear");
    }
  });
  renderState();
  run.textContent = sequence ? "Reset sequence" : "Run sequence";
  document.getElementById("liveStatusLabel").textContent =
    hold || (state.stopperEngaged && x === positions[1]) ? "Bottle held" :
    state.conveyorRunning ? "Bottle moving" : "Simulation idle";
}

function practiceCommand(path, label) {
  sequence = false;
  hold = 0;
  if (path.startsWith("conveyor/")) state.conveyorRunning = path.endsWith("start");
  if (path.startsWith("stopper/")) state.stopperEngaged = path.endsWith("engage");
  showPracticeState();
  addEvent(label, "Local simulation");
}

function animateBottle(now) {
  const dt = Math.min(0.1, (now - last) / 1000);
  last = now;
  if (state.conveyorRunning) {
    let next = x - dt * Number(speed.value) * 0.4;
    if (state.stopperEngaged && x >= positions[1] && next <= positions[1]) {
      next = positions[1];
      if (sequence) {
        if (!hold) hold = now + 1500;
        if (now >= hold) {
          hold = 0;
          state.stopperEngaged = false;
          addEvent("Stopper released", "Bottle moving to the exit");
        }
      }
    }
    if (next < 6) {
      next = 91;
      if (sequence) {
        state.conveyorRunning = sequence = false;
        addEvent("Sequence complete", "Next bottle ready");
      }
    }
    x = next;
    showPracticeState();
  }
  bottle.style.left = x + "%";
  requestAnimationFrame(animateBottle);
}

run.addEventListener("click", () => {
  sequence = !sequence;
  x = 91;
  hold = 0;
  state.conveyorRunning = state.stopperEngaged = sequence;
  addEvent(sequence ? "Sequence started" : "Sequence reset", "Local simulation");
  showPracticeState();
});
speed.addEventListener("input", setSpeed);
window.addEventListener("resize", locateSensors);
locateSensors();
setSpeed();
state.online = state.commandsEnabled = true;
document.getElementById("connectionLabel").textContent = "Local only";
document.getElementById("appApiStatus").textContent = "In this tab";
document.getElementById("optaAvailability").textContent = "Simulation";
updateControls();
showPracticeState();
requestAnimationFrame(animateBottle);
