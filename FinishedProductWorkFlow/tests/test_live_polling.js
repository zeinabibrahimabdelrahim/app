const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '../src/static/app.js'), 'utf8');
const start = source.indexOf('/* ---------- live polling ---------- */');
const samplesHeading = source.indexOf('SAMPLES VIEW', start);
const end = samplesHeading < 0 ? -1 : source.lastIndexOf('/*', samplesHeading);
assert(start >= 0 && end > start, 'live polling code must be present');
const pollingCode = source.slice(start, end);

function makeRuntime(pollError, healthError = null) {
  const classes = new Set();
  const text = { textContent: '' };
  const pill = {
    classList: {
      toggle(name, enabled) {
        if (enabled) classes.add(name);
        else classes.delete(name);
      },
    },
    title: '',
  };
  const calls = { health: 0, reload: 0 };
  let nextTimer = 1;
  const runtime = {
    S: {
      token: 'test-token',
      lastChatId: null,
      sampleTick: null,
      pollBusy: false,
      unreadByConv: {},
      chatEnabled: true,
    },
    $: (selector) => selector === '#livePill' ? pill : (selector === '#liveText' ? text : null),
    api: async () => {
      if (pollError) throw pollError;
      return {
        chat_max_id: 0,
        tick: '1:0',
        incoming: [],
        unread_by_conv: {},
        unread_total: 0,
        chat_enabled: true,
      };
    },
    fetch: async () => {
      calls.health += 1;
      if (healthError) throw healthError;
      return { status: 200 };
    },
    AbortController: class {
      abort() {}
    },
    setTimeout: () => nextTimer++,
    clearTimeout: () => {},
    Date: { now: () => 1000 },
    sessionStorage: { getItem: () => null, setItem: () => {} },
    document: { hidden: false, addEventListener() {} },
    window: { addEventListener() {} },
    location: { reload: () => { calls.reload += 1; } },
    console,
  };
  vm.createContext(runtime);
  vm.runInContext(pollingCode, runtime);
  runtime.startPolling();
  return { runtime, classes, text, pill, calls };
}

async function main() {
  const busy = new Error('temporary server error');
  busy.httpStatus = 500;
  let state = makeRuntime(busy);
  await state.runtime.pollOnce();
  assert.equal(state.text.textContent, 'Retrying');
  assert(state.classes.has('busy'));
  assert(!state.classes.has('offline'));
  assert.equal(state.calls.health, 0);

  state = makeRuntime(new Error('poll timed out'));
  await state.runtime.pollOnce();
  assert.equal(state.text.textContent, 'Retrying');
  assert(state.classes.has('busy'));
  assert(!state.classes.has('offline'));
  assert.equal(state.calls.health, 1);

  state = makeRuntime(new Error('service unavailable'), new Error('health unavailable'));
  await state.runtime.pollOnce();
  await state.runtime.pollOnce();
  await state.runtime.pollOnce();
  assert.equal(state.text.textContent, 'Offline');
  assert(state.classes.has('offline'));
  assert.equal(state.calls.health, 3);

  state.runtime.api = async () => ({
    chat_max_id: 0,
    tick: '1:0',
    incoming: [],
    unread_by_conv: {},
    unread_total: 0,
    chat_enabled: true,
  });
  await state.runtime.pollOnce();
  assert.equal(state.text.textContent, 'Live');
  assert(!state.classes.has('offline'));
  assert(!state.classes.has('busy'));
  console.log('Live polling status tests passed.');
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
