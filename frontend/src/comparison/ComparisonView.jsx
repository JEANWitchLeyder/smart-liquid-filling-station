import React, {useEffect, useMemo, useRef, useState} from 'react';
import {api, label, modes, n, scenarios, time} from '../api.js';
import {useComparison, ACTIVE} from './useComparison.js';
import {SIDES} from './data.js';
import ComparisonChart from './ComparisonChart.jsx';
import {ComparisonStation, BottleTable, BottleDetails} from './StationReadings.jsx';
import StationScene from './StationScene.jsx';
import {PageTitle, useExpand} from '../UI.jsx';
import './comparison.css';

const pairedScenarios = {...scenarios, pump_delay: 'Delayed pump response', sensor_noise: 'Sensor noise'};

const DEFAULT = {
  target_g: '80',
  tolerance_g: '1',
  mode: 'fixed',
  scenario: 'nominal',
  batch_size: '1',
  seed: '1133534',
  speed: '1',
};
const emptySeries = {conventional: [], ml: []};
const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

export default function ComparisonView({requested, models}) {
  const presentation = useExpand();
  const {browser, run, frames, network, online, id} = useComparison(requested);
  const [form, setForm] = useState(DEFAULT);
  const [pending, setPending] = useState(null);
  const [message, setMessage] = useState('');
  const [error, setError] = useState(false);
  const [fieldErrors, setFieldErrors] = useState({});
  const [selectedBottle, setSelectedBottle] = useState(null);
  const [plotTrial, setPlotTrial] = useState('');
  const [savedTrace, setSavedTrace] = useState(null);
  const pendingRef = useRef(false);
  const mounted = useRef(true);
  const runStatus = run?.status;
  const active = ACTIVE.includes(runStatus) || !!browser.worker?.active_id;
  const liveSelected = !!id && (ACTIVE.includes(runStatus) || id === browser.worker?.active_id);
  const display = frames.at(-1);
  const visibleModel = run?.snapshot?.model;
  const currentTrial = run?.snapshot?.trial;
  const traceTrial = plotTrial ? Number(plotTrial) : currentTrial;
  const bottles = run?.bottles || [];
  const count = bottles.length;
  const traceKey = bottles
    .filter((item) => item.trial === traceTrial)
    .map((item) => item.id)
    .join(',');
  const dbPair = useMemo(() => (traceKey ? traceKey.split(',') : []), [traceKey]);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);
  useEffect(() => {
    setSelectedBottle(null);
    setPlotTrial('');
  }, [id]);
  useEffect(() => {
    let alive = true;
    setSavedTrace(null);
    if (id && dbPair.length) {
      Promise.all(dbPair.map((bottle) => api(`/comparisons/${id}/bottles/${bottle}`)))
        .then((rows) => {
          if (alive) setSavedTrace(Object.fromEntries(rows.map((row) => [row.payload.station_id, row.trace])));
        })
        .catch(() => {});
    }
    return () => {
      alive = false;
    };
  }, [id, dbPair]);

  const series = useMemo(() => {
    if (plotTrial) return {...emptySeries, ...savedTrace};
    const selected = {...emptySeries};
    for (const side of SIDES) {
      // A finished side keeps its original time; no fabricated horizontal tail.
      const live = new Map();
      for (const frame of frames) {
        const station = frame.stations[side];
        live.set(station.time_s, station.measured_net_g);
      }
      selected[side] = savedTrace?.[side] || [...live];
    }
    return selected;
  }, [frames, savedTrace, plotTrial]);

  useEffect(() => {
    if (runStatus === 'completed') setMessage('');
  }, [runStatus]);
  const caption = online
    ? runStatus
      ? label(runStatus)
      : 'Comparison worker online'
    : 'Comparison data stale or unavailable';
  const scenariosSupported = Object.entries(pairedScenarios).filter(([key]) => key !== 'fault_demo');
  const defaults = run?.config || form;

  function navigate(to) {
    window.location.hash = 'simulation' + (to ? '/' + to : '');
  }

  async function send(action, settings) {
    if (pendingRef.current) return;
    pendingRef.current = true;
    setPending(action);
    setError(false);
    setFieldErrors({});
    setMessage('Waiting for simulation worker acknowledgment…');
    try {
      const {token} = await api('/bootstrap');
      const request =
        action === 'start'
          ? await api('/comparisons', settings, token)
          : await api('/comparisons/' + id + '/commands', {action, ...settings}, token);
      if (action === 'start') navigate(request.id);
      const deadline = Date.now() + 8500;
      while (mounted.current && Date.now() < deadline) {
        const ack = await api('/comparisons/commands/' + request.command_id);
        if (ack.status === 'rejected') throw new Error(ack.reason || 'Worker rejected the command');
        if (ack.status === 'completed') {
          setMessage(
            {
              start: 'Comparison started',
              pause: 'Both stations paused',
              resume: 'Both stations resumed',
              reset: 'Comparison reset. Previous bottle records remain available.',
              speed: 'Playback speed updated',
            }[action],
          );
          if (action === 'reset') navigate(null);
          return;
        }
        await pause(170);
      }
      if (mounted.current) throw new Error('Worker acknowledgment is unavailable');
    } catch (err) {
      if (mounted.current) {
        setError(true);
        setMessage(err.message);
        setFieldErrors(err.fields || {});
      }
    } finally {
      pendingRef.current = false;
      if (mounted.current) setPending(null);
    }
  }

  function field(name, title, input) {
    return (
      <label className="field" htmlFor={'compare-' + name}>
        <span>{title}</span>
        {React.cloneElement(input, {
          id: 'compare-' + name,
          value: active && run?.config ? String(run.config[name]) : form[name],
          onChange: (e) => setForm((old) => ({...old, [name]: e.target.value})),
          'aria-invalid': !!fieldErrors[name],
          'aria-describedby': fieldErrors[name] ? name + '-comparison-error' : undefined,
        })}
        {fieldErrors[name] && (
          <small className="field-error" id={name + '-comparison-error'}>
            {fieldErrors[name]}
          </small>
        )}
      </label>
    );
  }

  return (
    <>
      <PageTitle
        tools={
          <div className={'tag ' + (online ? 'success' : 'warning')} role="status">
            {caption}
          </div>
        }
      >
        3D Simulation
      </PageTitle>
      {(!online || network) && (
        <p className="notice warning" role="alert">
          Comparison worker connection is unavailable or stale. The view holds its last received values.
        </p>
      )}
      <div ref={presentation.ref} className={'paired' + (presentation.expanded ? ' expanded' : '')}>
        <section className="panel card comparison-setup">
          <header className="section-heading">
            <div>
              <h2>Paired run settings</h2>
              <p>Matched targets, tolerances and seeded disturbances</p>
            </div>
            {browser.items.length > 0 && (
              <label className="field">
                Comparison history (Asia/Taipei)
                <select value={requested || ''} onChange={(e) => navigate(e.target.value)}>
                  <option value="">Current / new comparison</option>
                  {browser.items.map((item) => (
                    <option key={item.id} value={item.id}>
                      {time(item.created_at)} · {label(item.status)}
                    </option>
                  ))}
                </select>
              </label>
            )}
          </header>
          <form
            onSubmit={(event) => {
              event.preventDefault();
              send('start', {
                ...form,
                ...Object.fromEntries(
                  ['target_g', 'tolerance_g', 'seed', 'speed', 'batch_size'].map((key) => [key, Number(form[key])]),
                ),
              });
            }}
          >
            <fieldset className="comparison-fields" disabled={active || !!pending}>
              <legend className="sr-only">Settings for the next comparison</legend>
              {field('target_g', 'Target (g)', <input type="number" min="20" max="200" step=".1" required />)}
              {field('tolerance_g', 'Tolerance (± g)', <input type="number" min=".1" max="10" step=".1" required />)}
              {field(
                'mode',
                'Conventional controller',
                <select>
                  {['timer', 'fixed', 'adaptive'].map((mode) => (
                    <option value={mode} key={mode}>
                      {modes[mode]}
                    </option>
                  ))}
                </select>,
              )}
              {field(
                'scenario',
                'Scenario',
                <select>
                  {scenariosSupported.map(([key, name]) => (
                    <option value={key} key={key}>
                      {name}
                    </option>
                  ))}
                </select>,
              )}
              {field('batch_size', 'Paired trials', <input type="number" min="1" max="50" step="1" required />)}
              {field('seed', 'Seed', <input type="number" min="0" max="4294967295" step="1" required />)}
            </fieldset>
            <div className="comparison-actions">
              <button type="button" onClick={presentation.toggle}>
                {presentation.expanded ? 'Exit presentation' : 'Presentation mode'}
              </button>
              <button className="primary" disabled={!online || active || !!pending}>
                Run paired comparison
              </button>
              <button
                type="button"
                disabled={!online || !liveSelected || !['running', 'paused'].includes(runStatus) || !!pending}
                onClick={() => send(runStatus === 'paused' ? 'resume' : 'pause')}
              >
                {runStatus === 'paused' ? 'Resume both' : 'Pause both'}
              </button>
              <button
                type="button"
                disabled={!id || !!pending || (liveSelected && !online)}
                onClick={() => (liveSelected ? send('reset') : navigate(null))}
              >
                Reset comparison
              </button>
              <label className="field comparison-speed">
                Speed
                <select
                  aria-label="Speed"
                  value={liveSelected ? String(run?.snapshot?.speed ?? form.speed) : form.speed}
                  disabled={!!pending || (liveSelected && !online)}
                  onChange={(event) =>
                    liveSelected
                      ? send('speed', {speed: Number(event.target.value)})
                      : setForm({...form, speed: event.target.value})
                  }
                >
                  <option value="0.5">0.5×</option>
                  <option value="1">1×</option>
                  <option value="2">2×</option>
                </select>
              </label>
              <span className="secondary" data-testid="comparison-clock">
                Simulated time {n(run?.snapshot?.sim_time_s, 2)} s
              </span>
            </div>
          </form>
          <p className="secondary">
            ML artifact · {visibleModel?.name || models[0]?.metadata?.selected_name || 'Unavailable'}
            {visibleModel?.id && <span className="mono"> · {visibleModel.id}</span>}
          </p>
          {run && !ACTIVE.includes(run.status) && (
            <p className="secondary">
              Recorded comparison · {run.config.batch_size} paired trials · {pairedScenarios[run.config.scenario]} ·
              seed {run.config.seed}
            </p>
          )}
          {defaults.scenario === 'flow_shift' && (
            <p className="notice info">The flow-rate factor changes for both stations after trial 2.</p>
          )}
          {['delayed_noisy', 'pump_delay', 'sensor_noise'].includes(defaults.scenario) && (
            <p className="notice warning">This stress scenario is outside the model’s training range.</p>
          )}
          {message && (
            <p className={'notice ' + (error ? 'danger' : 'info')} role={error ? 'alert' : 'status'}>
              {message}
            </p>
          )}
        </section>
        <section className="panel card stations">
          <header className="section-heading">
            <h2>Filling stations</h2>
            <small>Simulated · {presentation.expanded ? caption + ' · ' : ''}Orange target mark</small>
            {currentTrial && (
              <span className="tag">
                Trial {currentTrial} / {run.config.batch_size}
              </span>
            )}
          </header>
          <StationScene
            presenting={presentation.expanded}
            stations={display?.stations}
            config={{target_g: Number(defaults.target_g)}}
            bottle={run?.snapshot?.bottle}
            freeze={!online || runStatus !== 'running'}
          />
          <p className="secondary">Bottle level uses simulated liquid quantity. Readings use the station scale.</p>
          <div className="comparison-stations">
            {SIDES.map((side) => (
              <ComparisonStation
                key={side}
                side={side}
                station={display?.stations[side]}
                stats={run?.summary?.[side]}
                mode={defaults.mode}
                model={visibleModel}
                target={Number(defaults.target_g)}
                record={bottles.find((row) => row.trial === currentTrial && row.station_id === side)}
              />
            ))}
          </div>
        </section>
      </div>
      <section className="panel card">
        <header className="section-heading">
          <div>
            <h2>Paired scale traces</h2>
            <p>Sensor-derived mass plotted against each bottle’s own elapsed simulation time.</p>
          </div>
          {count > 0 && (
            <label className="field">
              Trace trial
              <select value={plotTrial} onChange={(e) => setPlotTrial(e.target.value)}>
                <option value="">Latest trial</option>
                {[...new Set(bottles.map((row) => row.trial))].map((trial) => (
                  <option key={trial} value={trial}>
                    Trial {trial}
                  </option>
                ))}
              </select>
            </label>
          )}
        </header>
        <ComparisonChart
          series={series}
          target={Number(defaults.target_g) || 80}
          tolerance={Number(defaults.tolerance_g) || 1}
          trial={traceTrial}
        />
      </section>
      <section className="panel card">
        <header className="section-heading">
          <div>
            <h2>Comparison records</h2>
            <p>Final outcomes use the settled synthetic reference balance.</p>
          </div>
          {count > 0 && <a href={`/api/comparisons/${id}/export`}>Export comparison CSV</a>}
        </header>
        <BottleTable bottles={bottles} select={setSelectedBottle} />
      </section>
      {selectedBottle && (
        <BottleDetails key={selectedBottle} run={id} id={selectedBottle} close={() => setSelectedBottle(null)} />
      )}
    </>
  );
}
