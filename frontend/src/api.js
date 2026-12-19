import {cloudRequest} from './cloud/client.js';

export const origin = 'SIMULATION — synthetic data';
// The cloud build (scripts/build-cloud.sh) answers requests with the in-browser lab instead of PHP.
export const cloud = import.meta.env?.VITE_CLOUD === '1';
export const modes = {timer: 'Timer', fixed: 'Fixed weight', adaptive: 'Adaptive', ml: 'Machine learning'};
export const scenarios = {
  nominal: 'Nominal', flow_shift: 'Flow shift',
  delayed_noisy: 'Delayed and noisy', fault_demo: 'Fault demonstration',
};
const taipei = new Intl.DateTimeFormat('en-GB', {
  timeZone: 'Asia/Taipei', dateStyle: 'medium', timeStyle: 'medium', hour12: false,
});
export const time = (value) => value ? taipei.format(new Date(value)) : '—';
export const n = (value, decimals = 2) => Number.isFinite(value) ? value.toFixed(decimals) : '—';
export const signed = (value) => Number.isFinite(value) ? (value > 0 ? '+' : '') + value.toFixed(2) : '—';
export const label = (value) => value ? value.replaceAll('_', ' ').toLowerCase().replace(/^./, c => c.toUpperCase()) : '—';
const faults = {NO_FLOW: 'No measured flow', SENSOR_TIMEOUT: 'Sensor timed out',
  SETTLE_TIMEOUT: 'Measurement did not settle', OVERFILL_LIMIT: 'Overfill limit exceeded',
  FILL_TIMEOUT: 'Fill timed out', ABORTED: 'Run aborted', WORKER_INTERRUPTED: 'Worker interrupted'};
export const faultLabel = (value) => faults[value] || label(value);

export async function api(path, body, token) {
  if (cloud) {
    const {ok, body: result} = await cloudRequest(path, body);
    if (!ok) throw Object.assign(new Error(result.error?.message || 'Request failed'), {fields: result.error?.fields});
    return result.data;
  }
  const response = await fetch('/api' + path, body === undefined ? undefined : {
    method: 'POST',
    headers: {'Content-Type': 'application/json', 'X-Filling-Token': token},
    body: JSON.stringify(body),
  });
  const result = await response.json();
  if (!response.ok) {
    throw Object.assign(new Error(result.error?.message || 'Request failed'), {fields: result.error?.fields});
  }
  return result.data;
}

export function appendPoint(previous, point) {
  const [elapsed, , , , fillId] = point;
  const last = previous.at(-1);
  const sameFill = last?.[4] === fillId;
  if (sameFill && elapsed <= last[0]) return previous;
  const points = sameFill ? previous : [];
  return [...points.filter(row => row[0] >= elapsed - 60).slice(-600), point];
}

export function connectivity(station, now = Date.now()) {
  if (!station) return 'Connecting';
  if (!station.last_seen_at) return 'Offline';
  if (now - Date.parse(station.last_seen_at) > 3000) return 'Stale';
  return station.online ? 'Connected' : 'Offline';
}
