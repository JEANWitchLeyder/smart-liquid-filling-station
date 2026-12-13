export const metrics = [
  ['mae_g', 'MAE (g)', 1],
  ['rmse_g', 'RMSE (g)', 1],
  ['bias_g', 'Bias (g)', 1],
  ['within_completed_rate', 'In tolerance', -1],
  ['successful_attempt_rate', 'Successful attempts', -1],
  ['median_cycle_s', 'Median cycle (s)', 1],
  ['faults', 'Faults', 1],
];
export function leaders(rows, key, direction) {
  const score = (row) => direction * (key === 'bias_g' ? Math.abs(row[key]) : row[key]);
  const valid = rows.filter((row) => Number.isFinite(row[key]));
  const best = Math.min(...valid.map(score));
  return new Set(valid.filter((row) => score(row) === best).map((row) => row.mode));
}
export function residual(row) {
  if (![row.settled_sensor_g, row.stop].every(Number.isFinite)) return {};
  const actual = row.settled_sensor_g - row.stop;
  return {actual, error: Number.isFinite(row.prediction) ? row.prediction - actual : null};
}
