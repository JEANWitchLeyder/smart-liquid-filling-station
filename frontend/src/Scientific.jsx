import React, {useEffect, useState} from 'react';
import {api, modes, n, scenarios, signed, time} from './api.js';
import {PageTitle, Panel} from './UI.jsx';
import {Ranking} from './Performance.jsx';
import {metrics, leaders, residual} from './metrics.js';
import {ErrorChart} from './Charts.jsx';

const percentage = (v) => (Number.isFinite(v) ? n(v * 100, 1) + '%' : '—');

function ExperimentTable({rows}) {
  const columns = metrics.map(([key, name, dir]) => ({key, name, best: leaders(rows, key, dir)}));
  return (
    <div className="table-scroll" role="region" tabIndex="0" aria-label="Controller metrics">
      <table>
        <thead>
          <tr>
            <th>Controller</th>
            {columns.map((c) => (
              <th key={c.key}>{c.name}</th>
            ))}
            <th>Completed / scheduled</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.mode}>
              <th scope="row">{modes[row.mode]}</th>
              {columns.map(({key, best}) => (
                <td className={best.has(row.mode) ? 'best' : ''} key={key}>
                  {best.has(row.mode) && <span className="sr-only">Best </span>}
                  {key.endsWith('_rate')
                    ? percentage(row[key])
                    : key === 'bias_g'
                      ? signed(row[key])
                      : key === 'faults'
                        ? row[key]
                        : n(row[key])}
                </td>
              ))}
              <td>
                {row.completed} / {row.scheduled}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function Experiments() {
  const [items, setItems] = useState(null);
  const [selected, setSelected] = useState('');
  const [experiment, setExperiment] = useState(null);
  const [scenario, setScenario] = useState('all');
  const [error, setError] = useState('');
  useEffect(() => {
    let alive = true;
    api('/experiments')
      .then((data) => {
        if (alive) {
          setItems(data);
          setSelected(data[0]?.id || '');
        }
      })
      .catch((err) => alive && setError(err.message));
    return () => {
      alive = false;
    };
  }, []);
  useEffect(() => {
    let alive = true;
    if (selected)
      api('/experiments/' + selected)
        .then((data) => alive && setExperiment(data))
        .catch((err) => alive && setError(err.message));
    return () => {
      alive = false;
    };
  }, [selected]);
  const manifest = experiment?.manifest;
  const rows = manifest?.summaries?.filter((row) => row.scenario === scenario) || [];
  const points = manifest?.points?.filter((row) => scenario === 'all' || row.scenario === scenario) || [];
  const base = experiment ? `/api/experiments/${experiment.id}/export?format=` : '';
  return (
    <>
      <PageTitle>Experiments</PageTitle>
      {error && (
        <p className="notice danger" role="alert">
          {error}
        </p>
      )}
      {items?.length === 0 && (
        <section className="panel card">
          <h2>Frozen evaluation</h2>
          <p className="empty">Not run. Experiment results appear here after a generated run is imported.</p>
        </section>
      )}
      {!items && !error && <p role="status">Loading experiments…</p>}
      {items?.length > 0 && (
        <section className="panel card">
          <header className="section-heading">
            <div>
              <h2>Controller comparison</h2>
              <p>
                {manifest
                  ? `${manifest.target_g} g target · ±${manifest.tolerance_g} g · ${manifest.scheduled_attempts} scheduled attempts`
                  : 'Loading experiment…'}
              </p>
            </div>
            {base && (
              <div className="link-row">
                <a href={base + 'csv'}>Raw CSV</a>
                <a href={base + 'summary'}>Summary CSV</a>
                <a href={base + 'json'}>Summary JSON</a>
                <a href={base + 'manifest'}>Manifest JSON</a>
              </div>
            )}
          </header>
          <div className="filters scientific-filters">
            {items.length > 1 && (
              <label className="field">
                Run
                <select value={selected} onChange={(e) => setSelected(e.target.value)}>
                  {items.map((item) => (
                    <option key={item.id} value={item.id}>
                      {time(item.completed_at)} · Asia/Taipei
                    </option>
                  ))}
                </select>
              </label>
            )}
            <label className="field">
              Scenario
              <select value={scenario} onChange={(e) => setScenario(e.target.value)}>
                <option value="all">All scenarios</option>
                {Object.entries(scenarios)
                  .filter(([key]) => key !== 'fault_demo')
                  .map(([key, name]) => (
                    <option key={key} value={key}>
                      {name}
                    </option>
                  ))}
              </select>
            </label>
          </div>
          {manifest && (
            <>
              {scenario === 'delayed_noisy' && (
                <p className="notice warning">Stress condition outside the predictor’s training range.</p>
              )}
              <ExperimentTable rows={rows} />
              <p className="secondary">
                In tolerance uses completed fills. Success uses all attempts. Underlining marks each column’s best
                result, including ties. Bias is ranked by distance from zero.
              </p>
              {manifest.blocks?.length > 0 && (
                <details>
                  <summary>Block-level variation</summary>
                  <div className="table-scroll" tabIndex="0">
                    <table>
                      <thead>
                        <tr>
                          <th>Scenario</th>
                          <th>Block</th>
                          <th>Controller</th>
                          <th>MAE (g)</th>
                          <th>Completed</th>
                        </tr>
                      </thead>
                      <tbody>
                        {manifest.blocks
                          .filter((row) => scenario === 'all' || row.scenario === scenario)
                          .map((row) => (
                            <tr key={`${row.scenario}-${row.block}-${row.mode}`}>
                              <td>{scenarios[row.scenario]}</td>
                              <td>{row.block}</td>
                              <td>{modes[row.mode]}</td>
                              <td>{n(row.mae_g)}</td>
                              <td>
                                {row.completed} / {row.scheduled}
                              </td>
                            </tr>
                          ))}
                      </tbody>
                    </table>
                  </div>
                </details>
              )}
            </>
          )}
        </section>
      )}
      {manifest && (
        <>
          <div className="comparison-plots">
            <Ranking rows={rows} />
            <Ranking rows={rows} metric="median_cycle_s" title="Median cycle time" unit="s" />
          </div>
          <section className="panel card">
            <header className="section-heading">
              <div>
                <h2>Error distribution</h2>
                <p>Each point is one completed fill. Faults remain in the comparison counts.</p>
              </div>
            </header>
            <ErrorChart points={points} tolerance={manifest.tolerance_g} />
          </section>
          <section className="panel card">
            <h2>Run provenance</h2>
            <dl className="facts">
              <div>
                <dt>Run ID</dt>
                <dd className="mono">{experiment.id}</dd>
              </div>
              <div>
                <dt>Source revision</dt>
                <dd>{experiment.source_revision}</dd>
              </div>
              <div>
                <dt>Master seed</dt>
                <dd>{manifest.master_seed}</dd>
              </div>
              <div>
                <dt>Frozen configuration</dt>
                <dd className="mono">{experiment.config_hash}</dd>
              </div>
              <div>
                <dt>Model ID</dt>
                <dd className="mono">{manifest.model_id}</dd>
              </div>
              <div>
                <dt>Closed-loop wall time</dt>
                <dd>{n(manifest.wall_runtime_s)} s</dd>
              </div>
              <div>
                <dt>Simulation time</dt>
                <dd>{n(manifest.simulated_duration_s)} s</dd>
              </div>
            </dl>
          </section>
        </>
      )}
    </>
  );
}

function PredictionTable({id, latest}) {
  const [rows, setRows] = useState(null);
  useEffect(() => {
    let alive = true;
    api('/models/' + id + '/predictions')
      .then((data) => alive && setRows(data))
      .catch(() => alive && setRows(false));
    return () => {
      alive = false;
    };
  }, [id, latest]);
  return (
    <Panel title="Residual prediction vs actual" tools={<small>Last 50 completed production fills · Simulated</small>}>
      <p>Actual residual is the settled scale reading minus the reading at cutoff. Error is predicted minus actual.</p>
      {rows?.length ? (
        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                <th>Fill</th>
                <th>Predicted (g)</th>
                <th>Actual (g)</th>
                <th>Error (g)</th>
                <th>Fallback</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => {
                const {actual, error} = residual(row);
                return (
                  <tr key={row.id}>
                    <td>
                      <a href={'#history/' + row.id}>{row.id.slice(0, 8)}</a>
                    </td>
                    <td>{n(row.prediction, 3)}</td>
                    <td>{n(actual, 3)}</td>
                    <td>{signed(error)}</td>
                    <td>{row.model_fallback || 'None'}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      ) : (
        <p>
          {rows === false
            ? 'Prediction records unavailable'
            : rows
              ? 'No completed production fills for this model'
              : 'Loading…'}
        </p>
      )}
    </Panel>
  );
}
export function Models({models, live}) {
  const [selected, setSelected] = useState('');
  const model =
    models.find((item) => item.id === selected) ||
    models.find((item) => item.id === live.station?.model_id) ||
    models[0];
  const m = model?.metadata;
  return (
    <>
      <PageTitle>AI Model</PageTitle>
      <section className="panel card">
        <header className="section-heading">
          <div>
            <h2>Model registry</h2>
            <p>Active production model · {live.station?.model_id || 'None'}</p>
          </div>
          {models.length > 1 && (
            <label className="field">
              Model
              <select value={model.id} onChange={(e) => setSelected(e.target.value)}>
                {models.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.metadata?.selected_name ? `${item.metadata.selected_name} · ${item.id}` : item.id}
                  </option>
                ))}
              </select>
            </label>
          )}
        </header>
        {!model && (
          <p className="empty">
            No trained model registered. Machine learning is unavailable until a local artifact is trained and imported.
          </p>
        )}
        {m && (
          <>
            <dl className="facts">
              <div>
                <dt>Version</dt>
                <dd className="mono">
                  {model.id} · v{m.format_version}
                </dd>
              </div>
              <div>
                <dt>Usable simulated labels</dt>
                <dd>
                  {m.usable_development_labels} · {m.generation?.batches} batches
                </dd>
              </div>
              <div>
                <dt>Validation MAE / bias</dt>
                <dd>
                  {n(m.validation_scores?.[m.kind]?.mae_g, 3)} / {signed(m.validation_scores?.[m.kind]?.bias_g)} g
                </dd>
              </div>
              <div>
                <dt>Predictor</dt>
                <dd>{m.selected_name}</dd>
              </div>
              <div>
                <dt>Train / validation / predictor-test batches</dt>
                <dd>
                  {m.batch_counts?.train} / {m.batch_counts?.validation} / {m.batch_counts?.test}
                </dd>
              </div>
              <div>
                <dt>Held-out predictor MAE</dt>
                <dd>{n(m.test_metrics?.mae_g, 3)} g</dd>
              </div>
              <div>
                <dt>Held-out predictor bias</dt>
                <dd>{signed(m.test_metrics?.bias_g)} g</dd>
              </div>
              <div>
                <dt>Recorded live fallback fills</dt>
                <dd>{model.fallback_count}</dd>
              </div>
              <div>
                <dt>Production fallback</dt>
                <dd>
                  {live.station?.model_id === model.id ? live.latest?.model_fallback || 'None reported' : 'Inactive'}
                </dd>
              </div>
              <div>
                <dt>Dataset seed</dt>
                <dd>{m.seed}</dd>
              </div>
              <div>
                <dt>SHA-256</dt>
                <dd className="mono">{model.sha256}</dd>
              </div>
            </dl>
            <h3>Online features</h3>
            <ul className="feature-list">
              {model.feature_schema.map((name) => (
                <li key={name}>
                  <code>{name}</code>
                </li>
              ))}
            </ul>
            <p>
              Training used 0.8–1.2 flow factors, 0.04–0.12 s actuator delays, 0.05–0.15 s sensor delays, and 0.05–0.25
              g sensor noise. The label is settled sensor mass minus the last reading at the stop decision.
            </p>
            <p className="notice warning">
              The delayed and noisy stress scenario exceeds the training delays and noise range.
            </p>
          </>
        )}
      </section>
      {model && <PredictionTable key={model.id} id={model.id} latest={live.recent[0]?.id} />}
      <section className="panel card">
        <h2>Simulator assumptions</h2>
        <dl className="facts">
          <div>
            <dt>Nominal flow</dt>
            <dd>12 g/s</dd>
          </div>
          <div>
            <dt>Physics / scale cadence</dt>
            <dd>0.01 s / 20 Hz</dd>
          </div>
          <div>
            <dt>Actuator / sensor delays</dt>
            <dd>0.08 s / 0.10 s</dd>
          </div>
          <div>
            <dt>Nominal sensor noise SD</dt>
            <dd>0.15 g</dd>
          </div>
          <div>
            <dt>Flow time constant</dt>
            <dd>0.12 s</dd>
          </div>
          <div>
            <dt>Default tolerance</dt>
            <dd>±1 g</dd>
          </div>
        </dl>
        <p>
          These are simulation settings. The model has no physical calibration, and all weighing and fault records are
          synthetic.
        </p>
      </section>
    </>
  );
}
