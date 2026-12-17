/**
 * Regression tests for the browser-side station dashboard.
 *
 * No network requests or hardware commands are sent. The DOM and fetch are
 * simulated, while the actual playground.js file is executed in a Node VM.
 * Run: node --test tests/test_playground_ui.cjs
 */

'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const scriptPath = path.join(
  __dirname,
  '..',
  'src',
  'liquid_personalization_app',
  'static',
  'playground',
  'js',
  'playground.js'
);
const script = fs.readFileSync(scriptPath, 'utf8');

function makeElement() {
  const classes = new Set();
  return {
    textContent: '',
    innerHTML: '',
    style: {},
    disabled: false,
    children: [],
    prepend(child) { this.children.unshift(child); },
    addEventListener() {},
    classList: {
      add(name) { classes.add(name); },
      remove(name) { classes.delete(name); },
      contains(name) { return classes.has(name); },
      toggle(name, enabled) {
        if (enabled === undefined ? !classes.has(name) : enabled) classes.add(name);
        else classes.delete(name);
      },
    },
  };
}

function dashboard(mode = 'real') {
  const nodes = new Map();
  const get = id => {
    if (!nodes.has(id)) nodes.set(id, makeElement());
    return nodes.get(id);
  };

  // The startup state request never resolves, so tests have exclusive control
  // over the state being applied. No real HTTP request is made.
  const context = {
    document: { body: { dataset: { stationMode: mode } }, getElementById: get, createElement: makeElement },
    window: { location: { pathname: '/liquid-personalization-app/playground' } },
    fetch: () => new Promise(() => {}),
    AbortController,
    setTimeout: () => 1,
    clearTimeout() {},
    setInterval: () => 0,
    console,
  };
  vm.createContext(context);
  vm.runInContext(script, context, { filename: 'playground.js' });
  return {
    context,
    get,
    apply: data => vm.runInContext(`applyServerState(${JSON.stringify({station_mode: mode, commands_enabled: true, ...data})})`, context),
    api: online => vm.runInContext(`updateApiStatus(${online})`, context),
  };
}

const readings = {
  sensor1_detected: true,
  sensor2_detected: false,
  conveyor_running: true,
  stopper_engaged: true,
};

test('available real OPTA displays readings and permits activation', () => {
  const ui = dashboard();
  ui.apply({ ...readings, opta_availability: 'AVAILABLE' });
  assert.equal(ui.get('optaAvailability').textContent, 'Available');
  assert.equal(ui.get('sensor1Status').textContent, 'Detected');
  assert.equal(ui.get('conveyorStatus').textContent, 'R2 on');
  assert.equal(ui.get('startConveyorButton').disabled, false);
  assert.equal(ui.get('engageStopperButton').disabled, false);
});

test('unavailable real OPTA hides cached readings and blocks activation', () => {
  const ui = dashboard();
  ui.apply({ ...readings, opta_availability: 'AVAILABLE' });
  ui.apply({ ...readings, opta_availability: 'UNAVAILABLE' });
  assert.equal(ui.get('optaAvailability').textContent, 'Unavailable');
  for (const id of ['sensor1Status', 'sensor2Status', 'conveyorStatus', 'stopperStatus', 'conveyorSceneState', 'stopperSceneState']) {
    assert.equal(ui.get(id).textContent, 'Unknown', id);
  }
  assert.equal(ui.get('conveyorVisual').classList.contains('is-running'), false);
  assert.equal(ui.get('stopperVisual').classList.contains('is-engaged'), false);
  assert.equal(ui.get('startConveyorButton').disabled, true);
  assert.equal(ui.get('engageStopperButton').disabled, true);
});

test('unknown OPTA availability fails closed for activation', () => {
  const ui = dashboard();
  ui.apply({ ...readings, opta_availability: 'UNKNOWN' });
  assert.equal(ui.get('sensor1Status').textContent, 'Unknown');
  assert.equal(ui.get('startConveyorButton').disabled, true);
  assert.equal(ui.get('engageStopperButton').disabled, true);
});

test('simulation works without physical OPTA availability', () => {
  const ui = dashboard('simulation');
  ui.apply(readings);
  assert.equal(ui.get('optaAvailability').textContent, 'Simulation');
  assert.equal(ui.get('conveyorStatus').textContent, 'Running');
  assert.equal(ui.get('startConveyorButton').disabled, false);
  assert.equal(ui.get('engageStopperButton').disabled, false);
});

test('API outage hides previously received readings and blocks activation', () => {
  const ui = dashboard();
  ui.apply({ ...readings, opta_availability: 'AVAILABLE' });
  ui.api(false);
  assert.equal(ui.get('optaAvailability').textContent, 'Unknown');
  assert.equal(ui.get('conveyorStatus').textContent, 'Unknown');
  assert.equal(ui.get('sensor1Status').textContent, 'Unknown');
  assert.equal(ui.get('startConveyorButton').disabled, true);
  assert.equal(ui.get('engageStopperButton').disabled, true);
});

test('successful command message does not claim verified physical motion', async () => {
  const ui = dashboard();
  ui.apply({ ...readings, opta_availability: 'AVAILABLE' });
  ui.context.fetch = async () => ({
    ok: true,
    json: async () => ({ ...readings, opta_availability: 'AVAILABLE' }),
  });
  await vm.runInContext('startConveyor()', ui.context);
  const entry = ui.get('eventList').children[0].innerHTML;
  assert.match(entry, /Conveyor start request submitted/);
  assert.match(entry, /physical operation not independently verified/i);
  assert.doesNotMatch(entry, /Simulation command accepted/);
});

test('read-only, disconnected and incomplete real responses block all relay requests', async () => {
  const ui = dashboard();
  let requests = 0;
  ui.context.fetch = async () => { requests++; };
  for (const response of [
    { ...readings, opta_availability: 'AVAILABLE', commands_enabled: false },
    { ...readings, opta_availability: 'UNAVAILABLE' },
    readings,
  ]) {
    ui.apply(response);
    for (const name of ['startConveyor', 'stopConveyor', 'engageStopper', 'releaseStopper']) {
      assert.equal(ui.get(name + 'Button').disabled, true);
      await vm.runInContext(name + '()', ui.context);
    }
  }
  assert.equal(requests, 0);
  assert.equal(ui.get('optaAvailability').textContent, 'Unknown');
});

test('real relay values never imply position, including after loss during a request', async () => {
  const ui = dashboard();
  ui.apply({ ...readings, stopper_engaged: false, opta_availability: 'AVAILABLE' });
  assert.equal(ui.get('stopperStatus').textContent, 'R4 off');
  assert.equal(ui.get('conveyorVisual').classList.contains('is-running'), false);
  let finish;
  let count = 0;
  ui.context.fetch = () => new Promise(resolve => { count++; finish = resolve; });
  const pending = vm.runInContext('engageStopper()', ui.context);
  await vm.runInContext('engageStopper()', ui.context);
  ui.apply({ ...readings, opta_availability: 'UNAVAILABLE' });
  finish({ok: true, json: async () => ({...readings, opta_availability:'AVAILABLE'})});
  await pending;
  assert.equal(count, 1);
  assert.equal(ui.get('stopperStatus').textContent, 'Unknown');
  assert.equal(ui.get('engageStopperButton').disabled, true);
  assert.match(ui.get('stationNotice').textContent, /may still move/);
});

test('timeout aborts a stalled poll and a later poll can recover', async () => {
  const ui = dashboard();
  ui.context.console = {error() {}};
  ui.apply({ ...readings, opta_availability: 'AVAILABLE' });
  vm.runInContext('statePollInFlight = false', ui.context);
  let abort;
  ui.context.setTimeout = cb => { abort = cb; };
  ui.context.fetch = (url, {signal}) => new Promise((resolve, reject) => {
    signal.addEventListener('abort', () => reject(new Error('timeout')));
  });
  const stalled = vm.runInContext('refreshLiveState()', ui.context);
  abort();
  await stalled;
  assert.equal(ui.get('stopperStatus').textContent, 'Unknown');
  assert.equal(ui.get('releaseStopperButton').disabled, true);
  ui.context.fetch = async () => ({ok:true, json: async () => ({
    ...readings, station_mode:'real', opta_availability:'AVAILABLE', commands_enabled:false,
  })});
  await vm.runInContext('refreshLiveState()', ui.context);
  assert.equal(ui.get('stopperStatus').textContent, 'R4 on');
  assert.equal(ui.get('releaseStopperButton').disabled, true);
});

test('local bottle sequence and manual controls never call the station API', () => {
  const nodes = new Map();
  function get(id) {
    if (!nodes.has(id)) {
      const node = makeElement();
      node.addEventListener = (name, handler) => { node[name] = handler; };
      node.value = '40';
      node.style.setProperty = (k, value) => { node.style[k] = value; };
      node.getBoundingClientRect = () => ({ left: 0, width: 100 });
      nodes.set(id, node);
    }
    return nodes.get(id);
  }
  let tick, calls = 0;
  const context = {
    document: {
      body: {dataset: {stationMode:'simulation', practice:'1'}},
      getElementById: get,
      createElement: makeElement,
      querySelector: id => ({getBoundingClientRect: () => ({
        left: id.includes('sensor1') ? 78 : 55, width: 0,
      })}),
    },
    window: {location:{pathname:'/playground'}, addEventListener() {}},
    fetch: () => { calls++; },
    requestAnimationFrame: fn => { tick = fn; },
    performance: { now: () => 0 },
  };
  vm.createContext(context);
  vm.runInContext(script, context);
  vm.runInContext(fs.readFileSync(path.join(path.dirname(scriptPath), 'practice.js'), 'utf8'), context);
  get('engageStopperButton').click();
  get('startConveyorButton').click();
  for (let i = 1; i <= 30; i++) tick(i * 100);
  assert.equal(get('liveStatusLabel').textContent, 'Bottle held');
  assert.equal(get('sensor2Status').textContent, 'Detected');
  get('releaseStopperButton').click();
  get('stopConveyorButton').click();
  get('speed').value = '100';
  get('speed').input();
  assert.equal(get('speedValue').textContent, '100%');
  get('runSequenceButton').click();
  for (let i = 31; i <= 80; i++) tick(i * 100);
  assert.equal(get('conveyorStatus').textContent, 'Stopped');
  assert.equal(get('stopperStatus').textContent, 'Released');
  assert.equal(calls, 0);
});

test('PWM preview changes only the local simulation link, even with R4 review active', () => {
  const {context, get, apply} = dashboard();
  apply({...readings, conveyor_running:false, stopper_engaged:false, opta_availability:'AVAILABLE',
    commands_enabled:false, r4_review:'ready'});
  let calls = 0;
  context.fetch = () => { calls++; };
  const slider = get('speed');
  slider.addEventListener = (name, fn) => { slider[name] = fn; };
  vm.runInContext('bindDutyPreview(document.getElementById("speed"), document.getElementById("speedValue"), document.getElementById("previewDetail"), document.getElementById("practiceLink"))', context);
  for (const value of ['1', '35', '100', '0']) {
    slider.value = value;
    slider.input();
    assert.equal(get('speedValue').textContent, value + '%');
    assert.equal(get('practiceLink').href, '?mode=simulation' + (value === '0' ? '' : '&speed=' + value));
    assert.equal(get('startConveyorButton').disabled, true);
  }
  assert.equal(calls, 0);
});
