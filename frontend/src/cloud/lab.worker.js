// Cloud edition: runs python/filling/browser.py (the station worker, controllers, plant, model
// loader and paired comparison of the local lab) in Pyodide. Requests from the dashboard arrive here
// instead of the PHP API. Finished records persist in this browser's IndexedDB.
let lab = null;
let pending = [];
let last = 0;
let changed = false;

function store(mode, action) {
  return new Promise((resolve, reject) => {
    const open = indexedDB.open('fill-lab', 1);
    open.onupgradeneeded = () => open.result.createObjectStore('state');
    open.onerror = () => reject(open.error);
    open.onsuccess = () => {
      const request = action(open.result.transaction('state', mode).objectStore('state'));
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    };
  });
}

async function start(base) {
  const {loadPyodide} = await import(/* @vite-ignore */ new URL('pyodide/pyodide.mjs', base).href);
  const py = await loadPyodide({indexURL: new URL('pyodide/', base).href});
  const files = await (await fetch(new URL('lab/files.json', base))).json();
  await Promise.all(files.map(async (name) => {
    const response = await fetch(new URL('lab/' + name, base));
    if (!response.ok) throw new Error('Missing lab file ' + name);
    const folder = '/lab/' + name.split('/').slice(0, -1).join('/');
    py.FS.mkdirTree(folder);
    py.FS.writeFile('/lab/' + name, new Uint8Array(await response.arrayBuffer()));
  }));
  let saved = null;
  try {
    saved = await store('readonly', (s) => s.get('state'));
  } catch {
    saved = null;
  }
  if (!saved) saved = await (await fetch(new URL('lab/seed.json', base))).text();
  py.globals.set('saved_state', saved);
  py.runPython(`
import json, sys
sys.path.insert(0, '/lab/python')
from filling.browser import Lab, response
lab = Lab(json.loads(saved_state))
`);
  const respond = py.globals.get('response');
  const state = py.runPython('lambda: json.dumps(lab.state())');
  const tick = py.runPython('lab.tick');
  const pyLab = py.globals.get('lab');
  lab = {
    call: (m) => JSON.parse(respond(pyLab, m.method, m.path, JSON.stringify(m.query || {}),
      m.body === undefined ? undefined : JSON.stringify(m.body))),
    state,
    tick,
  };
  last = performance.now();
  setInterval(() => {
    const now = performance.now();
    lab.tick((now - last) / 1000);
    last = now;
  }, 20);
  setInterval(save, 2000);
  for (const message of pending) answer(message);
  pending = [];
}

async function save() {
  if (!changed) return;
  changed = false;
  try {
    await store('readwrite', (s) => s.put(lab.state(), 'state'));
  } catch {
    changed = true;
  }
}

function answer(message) {
  try {
    const result = lab.call(message);
    if (message.method === 'POST') changed = true;
    if (message.path.startsWith('/api/fills') || message.path.startsWith('/api/comparisons')) changed = true;
    postMessage({id: message.id, ...result});
  } catch (error) {
    postMessage({id: message.id, status: 500,
      body: {error: {code: 'service_error', message: 'The in-browser lab could not complete the request', fields: {}}}});
    console.error(error);
  }
}

self.onmessage = (event) => {
  const message = event.data;
  if (message.type === 'start') {
    start(message.base).catch((error) => {
      console.error(error);
      postMessage({type: 'failed', message: String(error)});
    });
  } else if (message.type === 'reset') {
    store('readwrite', (s) => s.delete('state')).then(() => postMessage({id: message.id, status: 200, body: {data: null}}));
  } else if (lab) {
    answer(message);
  } else {
    pending.push(message);
  }
};
