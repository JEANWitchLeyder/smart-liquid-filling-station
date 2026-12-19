// Sends dashboard requests to the in-browser lab worker. Same paths and JSON shapes as the PHP API.
let worker = null;
let sequence = 0;
let failure = '';
const waiting = new Map();

function connect() {
  if (worker) return worker;
  worker = new Worker(new URL('./lab.worker.js', import.meta.url), {type: 'module'});
  worker.onmessage = ({data}) => {
    if (data.type === 'failed') {
      failure = data.message;
      for (const {reject} of waiting.values()) reject(new Error('The in-browser lab failed to start'));
      waiting.clear();
      return;
    }
    const entry = waiting.get(data.id);
    if (!entry) return;
    waiting.delete(data.id);
    entry.resolve(data);
  };
  worker.postMessage({type: 'start', base: new URL('./', document.baseURI).href});
  return worker;
}

function send(message) {
  const target = connect();
  if (failure) return Promise.reject(new Error('The in-browser lab failed to start'));
  return new Promise((resolve, reject) => {
    const id = ++sequence;
    waiting.set(id, {resolve, reject});
    target.postMessage({...message, id});
  });
}

function parse(path) {
  const [pathname, search = ''] = path.split('?');
  return {path: pathname, query: Object.fromEntries(new URLSearchParams(search))};
}

export async function cloudRequest(path, body) {
  const result = await send({...parse('/api' + path), method: body === undefined ? 'GET' : 'POST', body});
  return {ok: result.status < 400, body: result.body};
}

export async function cloudDownload(href) {
  const result = await send({...parse(href), method: 'GET'});
  if (!result.download) throw new Error(result.body?.error?.message || 'Export unavailable');
  const url = URL.createObjectURL(new Blob([result.download.content], {type: result.download.type}));
  const link = Object.assign(document.createElement('a'), {href: url, download: result.download.filename});
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function resetCloudData() {
  return send({type: 'reset'});
}

// Export links keep their /api/... addresses. In the cloud edition they are served by the worker.
export function interceptDownloads() {
  document.addEventListener('click', (event) => {
    const link = event.target.closest?.('a[href^="/api/"]');
    if (!link || event.defaultPrevented || event.button !== 0) return;
    event.preventDefault();
    cloudDownload(link.getAttribute('href')).catch((error) => console.error(error));
  });
}
