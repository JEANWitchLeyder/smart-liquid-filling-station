import React, {useEffect, useMemo, useState} from 'react';
import {api, n, signed} from './api.js';
import {PageTitle, Panel} from './UI.jsx';

// Categorical slots 1 and 2 of the validated dark palette: blue = AI result, orange = earlier result.
const BLUE = '#5b8fe0';
const ORANGE = '#e08a3c';
const SCENARIOS = [
  ['nominal', 'Nominal'],
  ['flow_shift', 'Flow shift'],
  ['delayed_noisy', 'Delayed & noisy'],
];
const pct = (v) => (Number.isFinite(v) ? n(v * 100, 1) + '%' : '—');
const within = (o) => (o ? `${o.within}/${o.scheduled}` : '—');
const FAULT_ORDER = ['no_flow', 'partial_clog', 'noise_burst'];

export function useAiReport() {
  const [report, setReport] = useState(null);
  useEffect(() => {
    let alive = true;
    api('/ai-lab')
      .then((data) => alive && setReport(data))
      .catch(() => alive && setReport(false));
    return () => {
      alive = false;
    };
  }, []);
  return report;
}

function Bars({rows, max, unit = '', format = (v) => n(v, 2), highlight}) {
  const top = max ?? Math.max(1e-9, ...rows.map((r) => r.value || 0));
  return (
    <div className="ai-bars" role="list">
      {rows.map((row) => (
        <div
          className={'ai-bar' + (highlight === row.key ? ' chosen' : '')}
          role="listitem"
          key={row.key}
          title={`${row.label}: ${format(row.value)}${unit}${row.note ? ' · ' + row.note : ''}`}
        >
          <span>{row.label}</span>
          <i>
            <b style={{width: Math.max(0, ((row.value || 0) * 100) / top) + '%', background: row.color || BLUE}} />
          </i>
          <span>
            {format(row.value)}
            {unit}
          </span>
        </div>
      ))}
    </div>
  );
}

function PairedBars({groups, before, after}) {
  // Two series per group: before (orange) and after (blue), always direct-labelled.
  return (
    <div className="ai-paired">
      <div className="ai-legend" aria-hidden="true">
        <span>
          <i style={{background: ORANGE}} />
          {before}
        </span>
        <span>
          <i style={{background: BLUE}} />
          {after}
        </span>
      </div>
      {groups.map((g) => (
        <div className="ai-pair" key={g.key}>
          <strong>{g.label}</strong>
          {[
            [before, g.before, ORANGE],
            [after, g.after, BLUE],
          ].map(([name, value, color]) => (
            <div className="ai-bar" key={name} title={`${g.label} · ${name}: ${g.format(value)}`}>
              <span>{name}</span>
              <i>
                <b style={{width: (Math.max(0, value || 0) * 100) / g.max + '%', background: color}} />
              </i>
              <span>{g.format(value)}</span>
            </div>
          ))}
        </div>
      ))}
    </div>
  );
}

function LineChart({points, xLabel, yLabel, threshold, marker, yMax, height = 190}) {
  const [hover, setHover] = useState(null);
  const width = 560;
  const pad = {l: 44, r: 12, t: 12, b: 40};
  const xs = points.map((p) => p[0]);
  const x0 = Math.min(...xs);
  const x1 = Math.max(...xs);
  const top = yMax ?? Math.max(...points.map((p) => p[1]), threshold || 0) * 1.1;
  const X = (v) => pad.l + ((v - x0) / (x1 - x0 || 1)) * (width - pad.l - pad.r);
  const Y = (v) => height - pad.b - (Math.min(v, top) / top) * (height - pad.t - pad.b);
  const path = points.map((p, i) => (i ? 'L' : 'M') + X(p[0]).toFixed(1) + ' ' + Y(p[1]).toFixed(1)).join('');
  const ticks = [0, top / 2, top];
  function move(event) {
    const box = event.currentTarget.getBoundingClientRect();
    const x = x0 + ((((event.clientX - box.left) / box.width) * width - pad.l) / (width - pad.l - pad.r)) * (x1 - x0);
    let best = points[0];
    for (const p of points) if (Math.abs(p[0] - x) < Math.abs(best[0] - x)) best = p;
    setHover(best);
  }
  return (
    <figure className="ai-line">
      <svg
        viewBox={`0 0 ${width} ${height}`}
        role="img"
        aria-label={`${yLabel} against ${xLabel}`}
        onMouseMove={move}
        onMouseLeave={() => setHover(null)}
      >
        {ticks.map((t) => (
          <g key={t}>
            <line x1={pad.l} x2={width - pad.r} y1={Y(t)} y2={Y(t)} stroke="var(--line)" />
            <text x={pad.l - 6} y={Y(t) + 4} textAnchor="end">
              {n(t, top < 3 ? 2 : 1)}
            </text>
          </g>
        ))}
        {marker != null && (
          <g>
            <rect x={X(marker[0])} y={pad.t} width={Math.max(0, X(marker[1]) - X(marker[0]))} height={height - pad.t - pad.b} fill="#ffffff0d" />
            <text x={X(marker[0]) + 4} y={pad.t + 12}>
              {marker[2]}
            </text>
          </g>
        )}
        {threshold != null && (
          <g>
            <line x1={pad.l} x2={width - pad.r} y1={Y(threshold)} y2={Y(threshold)} stroke="var(--sub)" strokeDasharray="4 4" />
            <text x={width - pad.r} y={Y(threshold) - 5} textAnchor="end">
              Alert threshold
            </text>
          </g>
        )}
        {[x0, (x0 + x1) / 2, x1].map((t) => (
          <text key={t} x={X(t)} y={height - pad.b + 14} textAnchor="middle">
            {x1 - x0 > 50 ? Math.round(t).toLocaleString() : n(t, 1)}
          </text>
        ))}
        <path d={path} fill="none" stroke={BLUE} strokeWidth="2" />
        <text x={(pad.l + width - pad.r) / 2} y={height - 6} textAnchor="middle">
          {xLabel}
        </text>
        {hover && (
          <g>
            <line x1={X(hover[0])} x2={X(hover[0])} y1={pad.t} y2={height - pad.b} stroke="var(--sub)" />
            <circle cx={X(hover[0])} cy={Y(hover[1])} r="4" fill={BLUE} stroke="var(--card)" strokeWidth="2" />
          </g>
        )}
      </svg>
      <figcaption>
        {hover ? `${xLabel} ${n(hover[0], 2)} · ${yLabel} ${n(hover[1], 3)}` : yLabel + ' · hover for values'}
      </figcaption>
    </figure>
  );
}

function Headline({report}) {
  const c = Object.fromEntries(report.controllers.map((row) => [row.key, row]));
  const best = c.ml_physics;
  const old = c.ml_original;
  const timer = c.timer;
  const fixed = c.fixed;
  const kg = (row) => (row.closed_loop.all.giveaway_g * report.costs.bottles) / 1000;
  return (
    <section className="summaries" aria-label="AI lab highlights">
      <Panel className="summary">
        <small>Bottles within ±1 g · study seeds</small>
        <strong>
          {within(best.closed_loop.all)} <em className="ai-was">was {within(old.closed_loop.all)}</em>
        </strong>
        <small>Physics-informed model vs original model</small>
      </Panel>
      <Panel className="summary">
        <small>Delayed &amp; noisy fills fixed</small>
        <strong>
          {within(best.closed_loop.delayed_noisy)} <em className="ai-was">was {within(old.closed_loop.delayed_noisy)}</em>
        </strong>
        <small>Outside the training range, without retraining on it</small>
      </Panel>
      <Panel className="summary">
        <small>Product given away per 100,000 bottles</small>
        <strong>
          {n(kg(best), 0)} kg <em className="ai-was">fixed weight {n(kg(fixed), 0)} kg</em>
        </strong>
        <small>Timer {n(kg(timer), 0)} kg · original ML {n(kg(old), 0)} kg</small>
      </Panel>
      <Panel className="summary">
        <small>Faults caught by the anomaly detector</small>
        <strong>
          {FAULT_ORDER.reduce((s, f) => s + report.anomaly.faults[f].detected, 0)}/
          {FAULT_ORDER.reduce((s, f) => s + report.anomaly.faults[f].fills, 0)}
        </strong>
        <small>
          False alarms on {report.anomaly.normal_test.flagged}/{report.anomaly.normal_test.fills} normal held-out fills
        </small>
      </Panel>
    </section>
  );
}

function Leaderboard({report}) {
  const [view, setView] = useState('closed_loop');
  const rows = report.leaderboard;
  const chosen = report.selected.key;
  return (
    <Panel
      title="1 · Model leaderboard"
      className="card"
      tools={
        <label className="field ai-inline">
          Closed-loop seeds
          <select value={view} onChange={(e) => setView(e.target.value)}>
            <option value="closed_loop">Study (frozen 240-attempt seeds)</option>
            <option value="confirmation">Confirmation (new, unseen seeds)</option>
          </select>
        </label>
      }
    >
      <p>
        Ten models predict the residual mass that still arrives after the pump stops. Each was trained on the same{' '}
        {report.dataset.splits.train} training batches, scored on {report.dataset.splits.validation} validation batches
        and then run in closed loop on 60 fills (20 per scenario). The selection rule picks the lowest validation error,
        so the closed-loop columns never influenced the choice.
      </p>
      <div className="table-scroll" role="region" tabIndex="0" aria-label="Model leaderboard">
        <table className="ai-table">
          <thead>
            <tr>
              <th>Model</th>
              <th>Features</th>
              <th>Parameters</th>
              <th>Validation MAE (g)</th>
              <th>Held-out MAE (g)</th>
              {SCENARIOS.map(([k, name]) => (
                <th key={k}>{name}</th>
              ))}
              <th>Within ±1 g</th>
              <th>Bottle MAE (g)</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => {
              const o = row[view];
              return (
                <tr key={row.key} className={row.key === chosen ? 'ai-chosen' : ''}>
                  <th scope="row">
                    {row.name}
                    {row.key === chosen && <span className="tag success">Selected</span>}
                  </th>
                  <td>{row.feature_set === 'v2' ? 'Physics (7)' : 'Original (5)'}</td>
                  <td>{row.parameters.toLocaleString()}</td>
                  <td>{n(row.validation.mae_g, 3)}</td>
                  <td>{n(row.test.mae_g, 3)}</td>
                  {SCENARIOS.map(([k]) => (
                    <td key={k}>{within(o[k])}</td>
                  ))}
                  <td>
                    <strong>{within(o.all)}</strong>
                  </td>
                  <td>{n(o.all.mae_g, 3)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <h3>Bottles within ±1 g, out of 60</h3>
      <Bars
        rows={rows.map((row) => ({
          key: row.key,
          label: `${row.name} · ${row.feature_set === 'v2' ? 'physics' : 'original'}`,
          value: row[view].all.within,
          color: row.feature_set === 'v2' ? BLUE : ORANGE,
        }))}
        max={60}
        format={(v) => n(v, 0)}
        highlight={chosen}
      />
      <p className="notice info">
        Lesson: with the original five features every model, from a straight line to a neural network, ends at{' '}
        {rows.find((r) => r.key === 'linear_v1')?.[view].all.within}/60. Better features mattered more than a bigger model.
        Orange bars use the original features; blue bars add the physics features.
      </p>
    </Panel>
  );
}

function FixStory({report}) {
  const c = Object.fromEntries(report.controllers.map((row) => [row.key, row]));
  const old = c.ml_original.closed_loop;
  const best = c.ml_physics.closed_loop;
  return (
    <Panel title="2 · Fixing the delayed and noisy failure" className="card">
      <p>
        The original model failed every delayed and noisy fill. Those fills have longer pump and sensor delays than any
        training example, so more liquid is still in flight when the pump stops. The fix is a physics-informed feature:
        a straight line fitted to the last 2 s of scale readings. Its slope is the flow, and its negative intercept equals
        flow × total dead time, which is exactly the mass still to arrive. A linear model can extrapolate that relation
        beyond the training range, so no delayed data was needed.
      </p>
      <PairedBars
        before="Original model"
        after="Physics-informed model"
        groups={SCENARIOS.map(([k, label]) => ({
          key: k,
          label: label + ' · within ±1 g of 20',
          before: old[k].within,
          after: best[k].within,
          max: 20,
          format: (v) => n(v, 0),
        }))}
      />
      <dl className="facts">
        <div>
          <dt>Mean absolute error, all 60 bottles</dt>
          <dd>
            {n(old.all.mae_g, 3)} g → {n(best.all.mae_g, 3)} g
          </dd>
        </div>
        <div>
          <dt>Delayed &amp; noisy bias</dt>
          <dd>
            {signed(old.delayed_noisy.bias_g)} g → {signed(best.delayed_noisy.bias_g)} g
          </dd>
        </div>
        <div>
          <dt>Confirmation seeds (unseen)</dt>
          <dd>
            {within(c.ml_original.confirmation.all)} → {within(c.ml_physics.confirmation.all)}
          </dd>
        </div>
        <div>
          <dt>Registered model</dt>
          <dd className="mono">{c.ml_physics.model_id}</dd>
        </div>
      </dl>
    </Panel>
  );
}

function Explainability({report, live}) {
  const [key, setKey] = useState(report.selected.key);
  const row = report.leaderboard.find((r) => r.key === key);
  const ex = report.explanation;
  const input = live.latest?.model_input;
  const usable = ex && live.station?.model_id === ex.model_id && input?.length === ex.features.length;
  const vector = usable ? input : ex?.baseline;
  const parts = ex
    ? ex.features.map((f, i) => ({
        key: f,
        label: ex.labels[i],
        value: ex.coefficients[i] * (vector[i] - ex.baseline[i]),
      }))
    : [];
  const prediction = ex ? ex.baseline_prediction + parts.reduce((s, p) => s + p.value, 0) : null;
  const span = Math.max(0.05, ...parts.map((p) => Math.abs(p.value)));
  return (
    <Panel
      title="3 · Explainability"
      className="card"
      tools={
        <label className="field ai-inline">
          Model
          <select value={key} onChange={(e) => setKey(e.target.value)}>
            {report.leaderboard.map((r) => (
              <option key={r.key} value={r.key}>
                {r.name} · {r.feature_set === 'v2' ? 'physics' : 'original'}
              </option>
            ))}
          </select>
        </label>
      }
    >
      <div className="ai-two">
        <div>
          <h3>Permutation feature importance</h3>
          <p>How much the held-out error grows when one feature is shuffled. Larger means the model relies on it more.</p>
          <Bars
            rows={[...row.importance]
              .sort((a, b) => b.mae_increase_g - a.mae_increase_g)
              .map((f) => ({key: f.feature, label: f.label, value: Math.max(0, f.mae_increase_g), note: `± ${n(f.sd_g, 3)} g`}))}
            unit=" g"
            format={(v) => n(v, 3)}
          />
        </div>
        {ex && (
          <div>
            <h3>Why the pump stops: live decision breakdown</h3>
            <p>
              {usable
                ? 'Live: the current production fill uses the selected model. Each bar is that feature’s push on the predicted residual, relative to an average training fill.'
                : 'Start a Machine learning batch with the selected model in Production to see live values. Until then this shows an average training fill.'}
            </p>
            <div className="ai-waterfall" role="list">
              <div className="ai-bar" role="listitem">
                <span>Average fill</span>
                <i />
                <span>{n(ex.baseline_prediction, 2)} g</span>
              </div>
              {parts.map((p) => (
                <div className="ai-bar diverging" role="listitem" key={p.key} title={`${p.label}: ${signed(p.value)} g`}>
                  <span>{p.label}</span>
                  <i>
                    <b
                      style={{
                        left: p.value < 0 ? 50 - (Math.abs(p.value) / span) * 50 + '%' : '50%',
                        width: (Math.abs(p.value) / span) * 50 + '%',
                        background: p.value < 0 ? ORANGE : BLUE,
                      }}
                    />
                  </i>
                  <span>{signed(p.value)} g</span>
                </div>
              ))}
              <div className="ai-bar total" role="listitem">
                <span>Predicted residual</span>
                <i />
                <span>{n(prediction, 2)} g</span>
              </div>
            </div>
            <small>Blue raises the stop margin (stop earlier), orange lowers it. Exact for this linear model.</small>
          </div>
        )}
      </div>
    </Panel>
  );
}

export function AnomalyStatus({anomaly, compact = false}) {
  if (!anomaly) return null;
  const score = anomaly.score;
  return (
    <div className={'ai-anomaly ' + (anomaly.alert ? 'alert' : 'ok')} role={anomaly.alert ? 'alert' : 'status'}>
      <strong>{anomaly.alert ? '⚠ AI anomaly alert' : 'AI anomaly monitor · normal'}</strong>
      <span>
        {anomaly.alert
          ? anomaly.label
          : score == null
            ? 'Waiting for 2 s of fill data'
            : `Anomaly score ${n(score, 2)} · alert at ${n(anomaly.threshold, 1)}`}
      </span>
      {!compact && score != null && (
        <i className="ai-meter">
          <b style={{width: Math.min(100, (score / (2 * anomaly.threshold)) * 100) + '%'}} />
          <em style={{left: '50%'}} />
        </i>
      )}
    </div>
  );
}

function Anomaly({report, live}) {
  const a = report.anomaly;
  const [fault, setFault] = useState('partial_clog');
  const example = a.examples[fault];
  const latest = live.latest?.anomaly;
  return (
    <Panel title="4 · Live anomaly detection" className="card">
      <p>
        The detector learned what a normal fill looks like from {a.meta.trained_windows.toLocaleString()} scale windows
        of {a.meta.trained_fills} normal training fills. A robust-covariance model (Minimum Covariance Determinant)
        scores how unusual the flow changes and signal noise are together, and a learned flow range ({n(a.meta.flow_range[0], 1)}–
        {n(a.meta.flow_range[1], 1)} g/s) catches flow that is wrong from the start. Twenty times per second the larger of
        the two becomes the anomaly score; two samples in a row at 1.0 or more raise an alert. It only warns; the
        rule-based safety faults still stop the pump.
      </p>
      {latest ? (
        <AnomalyStatus anomaly={latest} />
      ) : (
        <p className="notice info">
          Live monitor: start a Fault demonstration batch in Production and inject a partial clog or noise burst.
        </p>
      )}
      <div className="table-scroll" role="region" tabIndex="0" aria-label="Anomaly detection results">
        <table className="ai-table">
          <thead>
            <tr>
              <th>Injected fault (held-out plants)</th>
              <th>Detected by AI</th>
              <th>Median AI delay</th>
              <th>Caught by existing rules</th>
              <th>Median rule delay</th>
            </tr>
          </thead>
          <tbody>
            {FAULT_ORDER.map((f) => {
              const r = a.faults[f];
              return (
                <tr key={f}>
                  <th scope="row">{a.fault_labels[f]}</th>
                  <td>
                    {r.detected}/{r.fills} ({pct(r.detection_rate)})
                  </td>
                  <td>{r.median_latency_s == null ? '—' : n(r.median_latency_s, 2) + ' s'}</td>
                  <td>
                    {r.rule_detected}/{r.fills}
                  </td>
                  <td>{r.rule_median_latency_s == null ? 'Never' : n(r.rule_median_latency_s, 2) + ' s'}</td>
                </tr>
              );
            })}
            {a.clog_from_start && (
              <tr>
                <th scope="row">Partial clog for the whole fill</th>
                <td>
                  {a.clog_from_start.detected}/{a.clog_from_start.fills} ({pct(a.clog_from_start.detection_rate)})
                </td>
                <td>
                  {a.clog_from_start.median_latency_s == null ? '—' : n(a.clog_from_start.median_latency_s, 2) + ' s'}
                </td>
                <td>
                  {a.clog_from_start.rule_detected}/{a.clog_from_start.fills}
                </td>
                <td>{a.clog_from_start.rule_detected ? '—' : 'Never'}</td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
      <dl className="facts">
        <div>
          <dt>False alarms, normal held-out fills</dt>
          <dd>
            {a.normal_test.flagged}/{a.normal_test.fills}
          </dd>
        </div>
        {a.cause_named && (
          <div>
            <dt>Likely cause named correctly</dt>
            <dd>
              {a.cause_named.correct}/{a.cause_named.alerts} alerts
            </dd>
          </div>
        )}
        {SCENARIOS.map(([k, label]) => (
          <div key={k}>
            <dt>Study scenario flagged · {label}</dt>
            <dd>
              {a.study_scenarios[k].flagged}/{a.study_scenarios[k].fills}
            </dd>
          </div>
        ))}
      </dl>
      {a.study_scenarios.delayed_noisy.flagged > 0 && (
        <p className="notice warning">
          The detector flags {a.study_scenarios.delayed_noisy.flagged} of 20 delayed and noisy fills. Their 0.30 g sensor
          noise is above anything in normal training (0.05–0.25 g), so this is an “outside normal operation” warning
          rather than a fault.
        </p>
      )}
      <div className="ai-example">
        <label className="field ai-inline">
          Example fill
          <select value={fault} onChange={(e) => setFault(e.target.value)}>
            {FAULT_ORDER.map((f) => (
              <option key={f} value={f}>
                {a.fault_labels[f]}
              </option>
            ))}
          </select>
        </label>
        <LineChart
          points={example.points}
          xLabel="Fill time (s)"
          yLabel="Anomaly score (alert at 1.0)"
          threshold={example.threshold}
          marker={[example.injected_at, example.first_alert_s, 'Fault injected → alert']}
          yMax={Math.min(Math.max(...example.points.map((p) => p[1])) * 1.05, example.threshold * 4)}
        />
      </div>
    </Panel>
  );
}

function Waste({report}) {
  const [price, setPrice] = useState(report.costs.default_price_per_kg);
  const [reject, setReject] = useState(report.costs.default_reject_cost);
  const [bottles, setBottles] = useState(report.costs.bottles);
  const [seeds, setSeeds] = useState('closed_loop');
  const rows = useMemo(
    () =>
      report.controllers.map((c) => {
        const o = c[seeds].all;
        const kg = (o.giveaway_g * bottles) / 1000;
        const rejects = o.underfill_rate * bottles;
        return {...c, kg, rejects, cost: kg * price + rejects * reject};
      }),
    [report, price, reject, bottles, seeds],
  );
  const num = (v, set, min = 0) => (e) => {
    const value = Number(e.target.value);
    if (Number.isFinite(value) && value >= min) set(value);
  };
  return (
    <Panel title="5 · Waste and cost" className="card">
      <p>
        Overfilled product is given away for free and underfilled bottles (more than 1 g short) are rejected. These
        figures scale the simulated bottle errors to a production run. Prices are assumptions; change them below.
      </p>
      <div className="ai-inputs">
        <label className="field">
          Bottles
          <input type="number" min="1" step="1000" value={bottles} onChange={num(setBottles, 1)} />
        </label>
        <label className="field">
          Product price ({report.costs.currency}/kg)
          <input type="number" min="0" step="0.1" value={price} onChange={num(setPrice)} />
        </label>
        <label className="field">
          Cost per rejected bottle ({report.costs.currency})
          <input type="number" min="0" step="0.05" value={reject} onChange={num(setReject)} />
        </label>
        <label className="field">
          Seeds
          <select value={seeds} onChange={(e) => setSeeds(e.target.value)}>
            <option value="closed_loop">Study seeds</option>
            <option value="confirmation">Confirmation seeds</option>
          </select>
        </label>
      </div>
      <div className="table-scroll" role="region" tabIndex="0" aria-label="Waste and cost">
        <table className="ai-table">
          <thead>
            <tr>
              <th>Controller</th>
              <th>Mean giveaway per bottle</th>
              <th>Product given away</th>
              <th>Underfilled rejects</th>
              <th>Estimated cost</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.key}>
                <th scope="row">{r.name}</th>
                <td>{n(r[seeds].all.giveaway_g, 3)} g</td>
                <td>{n(r.kg, 0)} kg</td>
                <td>{Math.round(r.rejects).toLocaleString()}</td>
                <td>
                  <strong>
                    {Math.round(r.cost).toLocaleString()} {report.costs.currency}
                  </strong>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <h3>Estimated cost per {bottles.toLocaleString()} bottles</h3>
      <Bars
        rows={rows.map((r) => ({key: r.key, label: r.name, value: r.cost, color: r.type === 'conventional' ? ORANGE : BLUE}))}
        unit={' ' + report.costs.currency}
        format={(v) => Math.round(v).toLocaleString()}
      />
      <small>Orange: conventional controllers. Blue: AI controllers. Lower is better.</small>
    </Panel>
  );
}

function Reinforcement({report}) {
  const rl = report.rl;
  const curve = rl.curve.filter((c) => c.mean_abs_error_g != null).map((c) => [c.episode, c.mean_abs_error_g]);
  const c = Object.fromEntries(report.controllers.map((row) => [row.key, row]));
  return (
    <Panel title="6 · Reinforcement learning agent" className="card">
      <p>
        A Q-learning agent learned when to stop the pump purely by trial and error: {rl.episodes.toLocaleString()} simulated
        fills, with a reward of minus the final scale error. It was never told the physics. Its state is the in-flight
        mass and the remaining gap to the target; its actions are keep pumping or stop.
      </p>
      <div className="ai-two">
        <div>
          <h3>Learning curve</h3>
          <LineChart points={curve} xLabel="Training episode" yLabel="Mean absolute error of greedy fills (g)" />
        </div>
        <div>
          <h3>Closed-loop results</h3>
          <div className="table-scroll" role="region" tabIndex="0" aria-label="Reinforcement learning results">
            <table className="ai-table">
              <thead>
                <tr>
                  <th>Controller</th>
                  {SCENARIOS.map(([k, label]) => (
                    <th key={k}>{label}</th>
                  ))}
                  <th>All</th>
                </tr>
              </thead>
              <tbody>
                {['timer', 'ml_original', 'rl', 'ml_physics'].map((k) => (
                  <tr key={k} className={k === 'rl' ? 'ai-chosen' : ''}>
                    <th scope="row">{c[k].name}</th>
                    {SCENARIOS.map(([s]) => (
                      <td key={s}>{within(c[k].closed_loop[s])}</td>
                    ))}
                    <td>
                      <strong>{within(c[k].closed_loop.all)}</strong>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="notice info">
            The agent learns a lookup table, so like the tree models it cannot extrapolate to in-flight masses it never
            experienced. The physics-informed linear model remains the best controller.
          </p>
        </div>
      </div>
    </Panel>
  );
}

export function AILab({live}) {
  const report = useAiReport();
  return (
    <>
      <PageTitle tools={<span className="secondary">All results simulated · reproducible with python -m filling ai-lab</span>}>
        AI Lab
      </PageTitle>
      {report === null && <p role="status">Loading AI lab results…</p>}
      {report === false && <p className="notice danger">AI lab report unavailable. Run python -m filling ai-lab.</p>}
      {report && (
        <>
          <Headline report={report} />
          <Leaderboard report={report} />
          <FixStory report={report} />
          <Explainability report={report} live={live} />
          <Anomaly report={report} live={live} />
          <Waste report={report} />
          <Reinforcement report={report} />
          <p className="secondary">
            Report generated {report.generated_at} · study {report.study.frozen_id} · {report.study.attempts_rechecked}{' '}
            archived attempts re-run and matched exactly · runtime {n(report.wall_runtime_s, 0)} s
          </p>
        </>
      )}
    </>
  );
}
