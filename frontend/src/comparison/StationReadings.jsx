import React, {useEffect, useState} from 'react';
import {api, faultLabel, label, modes, n, signed} from '../api.js';
import {STAGES} from './data.js';
import {MassChart} from '../Charts.jsx';

export function ComparisonStation({side, station, stats, mode, model, target, record}) {
  const count = stats?.completed || 0;
  const final = station?.final;
  const outcome =
    typeof final?.within_tolerance === 'boolean'
      ? final.within_tolerance
        ? 'Within tolerance'
        : 'Outside tolerance'
      : final
        ? final.status === 'fault'
          ? faultLabel(final.fault_code)
          : label(final.status)
        : '—';
  const rate = count ? `${n((100 * stats.within) / count, 1)}% · ${stats.within}/${count}` : '— · 0 completed';
  return (
    <section
      className="comparison-readings"
      aria-label={side === 'ml' ? 'Machine learning readings' : 'Conventional readings'}
    >
      <div className="comparison-station-title">
        <i className={side} />
        <h3>{side === 'ml' ? 'Machine learning' : 'Conventional'}</h3>
        {side !== 'ml' && <span className="secondary">{modes[mode]}</span>}
      </div>
      <div className="comparison-scale" data-testid={side + '-mass'}>
        {n(station?.measured_net_g)} <small>g measured</small>
      </div>
      <dl className="comparison-facts">
        <div>
          <dt>Process</dt>
          <dd data-testid={side + '-stage'}>{STAGES[station?.stage] || '—'}</dd>
        </div>
        <div>
          <dt>Pump command</dt>
          <dd>{station ? (station.pump_on ? 'On' : 'Off') : '—'}</dd>
        </div>
        <div>
          <dt>Simulated flow</dt>
          <dd>{n(station?.visualization?.simulated_flow_g_s)} g/s</dd>
        </div>
        <div>
          <dt>Target</dt>
          <dd>{n(station?.target_g ?? target)} g</dd>
        </div>
        <div>
          <dt>Pump cutoff</dt>
          <dd>{n(station?.stop_time_s)} s</dd>
        </div>
        <div>
          <dt>Filling duration</dt>
          <dd>{n(station?.fill_duration_s ?? record?.fill_duration_s)} s</dd>
        </div>
        <div>
          <dt>Stop reading</dt>
          <dd>{n(station?.stop_measured_g)} g</dd>
        </div>
        <div>
          <dt>Bottle time</dt>
          <dd data-testid={side + '-time'}>{n(station?.time_s, 2)} s</dd>
        </div>
        <div>
          <dt>Settled station scale</dt>
          <dd>{n(final?.settled_sensor_g)} g</dd>
        </div>
        <div>
          <dt>Final synthetic reference</dt>
          <dd data-testid={side + '-reference'}>{n(final?.reference_net_g)} g</dd>
        </div>
        <div>
          <dt>Signed error</dt>
          <dd>{signed(final?.error_g)} g</dd>
        </div>
        <div>
          <dt>Outcome</dt>
          <dd>{outcome}</dd>
        </div>
        <div>
          <dt>Completed / faulted</dt>
          <dd>
            {count} / {stats?.faulted || 0}
          </dd>
        </div>
        <div>
          <dt>Within tolerance (completed)</dt>
          <dd>{rate}</dd>
        </div>
        <div>
          <dt>Mean absolute error</dt>
          <dd>{n(stats?.mae_g)} g</dd>
        </div>
        <div>
          <dt>Mean cycle time</dt>
          <dd>{n(stats?.mean_cycle_s)} s</dd>
        </div>
      </dl>
      {side === 'ml' && (
        <>
          <p className="secondary">
            Model {model?.name || '—'}
            {model?.version ? ` · artifact v${model.version}` : ''}
          </p>
          <p className="secondary">
            Predicted residual <strong>{n(station?.prediction_g)} g</strong>
          </p>
          {model?.message && (
            <p className="notice warning" role="status">
              {model.message}
            </p>
          )}
          {(station?.runtime_fallbacks?.length > 0 || (station?.model_fallback && station.stop_time_s != null)) && (
            <p className="notice warning" role="status">
              Fixed-weight fallback ·{' '}
              {(station.runtime_fallbacks?.length ? station.runtime_fallbacks : [station.model_fallback])
                .map(label)
                .join(', ')}
            </p>
          )}
        </>
      )}
    </section>
  );
}

export function BottleTable({bottles, select}) {
  if (!bottles.length) return <p className="empty">Bottle records appear here as the stations finish.</p>;
  return (
    <div className="table-scroll" tabIndex="0" aria-label="Comparison bottle records">
      <table>
        <thead>
          <tr>
            {['Trial', 'Controller', 'Station scale (g)', 'Reference (g)', 'Error (g)', 'Tolerance', 'Cycle (s)'].map(
              (text) => (
                <th scope="col" key={text}>
                  {text}
                </th>
              ),
            )}
          </tr>
        </thead>
        <tbody>
          {bottles.map((row) => (
            <tr key={row.id}>
              <th scope="row">
                <button
                  className="text-button"
                  onClick={() => select(row.id)}
                  aria-label={`Open ${modes[row.controller]} trial ${row.trial} bottle`}
                >
                  {row.trial}
                </button>
              </th>
              <td>{modes[row.controller]}</td>
              <td>{n(row.settled_sensor_g)}</td>
              <td>{n(row.reference_net_g)}</td>
              <td>{signed(row.error_g)}</td>
              <td>
                {row.status === 'completed'
                  ? row.within_tolerance
                    ? 'Within tolerance'
                    : 'Outside tolerance'
                  : row.status === 'fault'
                    ? faultLabel(row.fault_code)
                    : label(row.status)}
              </td>
              <td>{n(row.cycle_duration_s)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function BottleDetails({run, id, close}) {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  useEffect(() => {
    let present = true;
    api(`/comparisons/${run}/bottles/${id}`)
      .then((value) => {
        if (present) setData(value);
      })
      .catch((err) => {
        if (present) setError(err.message);
      });
    return () => {
      present = false;
    };
  }, [id, run]);
  const row = data?.payload;
  return (
    <section className="panel card">
      <header className="section-heading">
        <h2>Bottle detail</h2>
        <button onClick={close}>Close bottle detail</button>
      </header>
      {error && (
        <p className="notice danger" role="alert">
          {error}
        </p>
      )}
      {row && (
        <>
          <dl className="comparison-detail">
            <div>
              <dt>Trial / controller</dt>
              <dd>
                {row.trial} · {modes[row.controller]}
              </dd>
            </div>
            <div>
              <dt>Bottle ID</dt>
              <dd className="mono">{row.id}</dd>
            </div>
            <div>
              <dt>Paired disturbance seed</dt>
              <dd className="mono">{row.paired_seed}</dd>
            </div>
            <div>
              <dt>Stop reading / threshold</dt>
              <dd>
                {n(row.stop_measured_g)} / {n(row.cutoff_g)} g
              </dd>
            </div>
            <div>
              <dt>Settled station scale</dt>
              <dd>{n(row.settled_sensor_g)} g</dd>
            </div>
            <div>
              <dt>Final synthetic reference</dt>
              <dd>{n(row.reference_net_g)} g</dd>
            </div>
            <div>
              <dt>Residual estimate at stop</dt>
              <dd>{n(row.prediction_g)} g</dd>
            </div>
            <div>
              <dt>Fallback / fault</dt>
              <dd>
                {label(row.model_fallback)} / {faultLabel(row.fault_code)}
              </dd>
            </div>
          </dl>
          <MassChart points={data.trace} target={row.target_g} tolerance={row.tolerance_g} stop={row.stop_time_s} />
          <details>
            <summary>Evaluator details</summary>
            <p>Simulator ground truth at completion · {n(data.evaluator.true_net_g)} g</p>
          </details>
        </>
      )}
    </section>
  );
}
