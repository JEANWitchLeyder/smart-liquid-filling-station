export const SIDES = ['conventional', 'ml'];
export const COLORS = {conventional: '#efeff0', ml: '#ff534b'};
export const STAGES = {
  POSITIONING: 'Position bottle', TARING: 'Tare scale', FILLING: 'Fill bottle',
  RESIDUAL_FLOW: 'Pump stopped · residual flow', SETTLING: 'Settle scale',
  RECORDING: 'Classify bottle', REMOVING: 'Move bottle out', COMPLETE: 'Bottle complete',
  FAULT: 'Fault', ABORTED: 'Stopped',
};
export const GEOMETRY = {density_g_ml: 1, inner_radius_cm: 2.4, body_height_cm: 13};
export const UNIT_CM = 0.105;

export function liquidHeight(mass, geometry = GEOMETRY) {
  if (!Number.isFinite(mass) || !geometry || geometry.density_g_ml <= 0 || geometry.inner_radius_cm <= 0) return 0;
  const heightCm = mass / (geometry.density_g_ml * Math.PI * geometry.inner_radius_cm ** 2);
  return Math.max(0, Math.min(geometry.body_height_cm, heightCm)) * UNIT_CM;
}

export function appendFrames(previous, frames = []) {
  if (!frames.length) return previous;
  const first = frames[0];
  const current = previous.at(-1);
  if (current && first.trial < current.trial) return previous;
  const sameTrial = current?.trial_id === first.trial_id;
  const merged = new Map((sameTrial ? previous : []).map(frame => [frame.tick, frame]));
  for (const frame of frames) merged.set(frame.tick, frame);
  return [...merged.values()].sort((a, b) => a.tick - b.tick).slice(-601);
}

export function flowSample(station, geometry = GEOMETRY) {
  if (!station?.visualization) return {level: 0, position: 0, flow: 0};
  let position = 0;
  if (station.stage === 'POSITIONING') position = -1.65 * Math.max(0, 1 - station.stage_elapsed_s / .5);
  if (station.stage === 'REMOVING') position = 1.65 * Math.min(1, station.stage_elapsed_s / .5);
  if (station.stage === 'COMPLETE') position = 1.65;
  return {
    level: liquidHeight(station.visualization.true_liquid_g, geometry),
    position,
    flow: station.visualization.simulated_flow_g_s,
  };
}
