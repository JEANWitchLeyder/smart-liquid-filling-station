import React, {useEffect, useRef, useState} from 'react';
import {AnomalyStatus} from './AILab.jsx';
import {api, faultLabel, label, modes, n, signed} from './api.js';
import {PageTitle} from './UI.jsx';
import {usePacing} from './stationActions.js';
import {MassChart} from './Charts.jsx';
import {FillTable} from './Records.jsx';

const actionLabels = {start_batch: 'Start batch', stop_after_current: 'Stop after current',
  abort: 'Abort run', reset_fault: 'Reset fault', inject_fault: 'Inject fault'};

function Summary({name, children, hint}) {
  return <div className="summary panel"><span>{name}</span><strong>{children}</strong><small>{hint}</small></div>;
}

export default function Live({live, models, scenarioOptions}) {
  const pacing=usePacing(live);
  const {station, latest, points, recent, connection, issue, feed} = live;
  const [form, setForm] = useState({target_g: '80', controller: 'fixed', scenario_id: 'nominal', batch_size: '5', model_id: ''});
  const [pending, setPending] = useState({});
  const [message, setMessage] = useState('');
  const [failed, setFailed] = useState(false);
  const [fields, setFields] = useState({});
  const [fault, setFault] = useState('no_flow');
  const [duration, setDuration] = useState('15');
  const alive = useRef(true);
  const active = station?.active_job_id || station?.payload?.active_job_id;
  const faultJob = station?.payload?.fault_job_id;
  const phase = active ? latest?.state || station?.state : station?.state;
  const ready = connection === 'Connected';
  const running = ready && active && station?.job_status === 'running';
  const latestFill = recent.find(fill => fill.error_g != null);
  const currentMode = station?.mode || form.controller;
  const faultScenario = (station?.scenario_id || form.scenario_id) === 'fault_demo';
  const target = latest?.target_g ?? station?.target_g ?? Number(form.target_g);
  const formModel = form.model_id || models[0]?.id || '';
  const faultCode = station?.payload?.fault_code;
  const displayedCount = active ? Math.max(station?.completed_count || 0, station?.payload?.completed_count || 0) : null;

  useEffect(() => {
    alive.current = true;
    return () => { alive.current = false; };
  }, []);

  function edit(name, value) {
    setForm(old => ({...old, [name]: value}));
    setFields(old => ({...old, [name]: null}));
  }

  async function send(action) {
    setPending(old => ({...old, [action]: true}));
    setFailed(false);
    setFields({});
    setMessage(`${actionLabels[action]} · awaiting worker acknowledgment`);
    try {
      const {token} = await api('/bootstrap');
      const requested = action === 'start_batch' ? await api('/jobs', {
        ...form, target_g: Number(form.target_g), batch_size: Number(form.batch_size),
        model_id: form.controller === 'ml' ? formModel : null,
      }, token) : await api(`/jobs/${action === 'reset_fault' ? faultJob : active}/commands`, {
        action, fault, duration_s: Number(duration),
      }, token);
      await live.refresh();
      const deadline = Date.now() + (action === 'stop_after_current' ? 85000 : 13000);
      while (alive.current && Date.now() < deadline) {
        const ack = await api('/commands/' + requested.command_id);
        if (['rejected', 'expired'].includes(ack.status)) throw new Error(ack.error_code || label(ack.status));
        if (ack.status === 'accepted' && action === 'stop_after_current') {
          setMessage('Worker acknowledged the stop request. Current fill is finishing.');
        }
        if (ack.status === 'completed') {
          const latency = ack.detail?.communication_latency_ms;
          setMessage(`${actionLabels[action]} · confirmed by worker${Number.isFinite(latency) ? ` · ${n(latency, 1)} ms request to worker` : ''}`);
          await live.refresh();
          return;
        }
        await new Promise(resolve => setTimeout(resolve, 300));
      }
      if (alive.current) throw new Error('Worker confirmation is still unavailable');
    } catch (err) {
      if (alive.current) {
        setMessage(err.message);
        setFailed(true);
        setFields(err.fields || {});
      }
    } finally {
      if (alive.current) setPending(old => ({...old, [action]: false}));
    }
  }

  function field(name, title, control) {
    return <label className="field" htmlFor={name}><span>{title}</span>
      {React.cloneElement(control, {
        id: name, value: name === 'model_id' ? station?.model_id || formModel :
          (active ? station?.[name === 'controller' ? 'mode' : name] ?? form[name] : form[name]),
        onChange: event => edit(name, event.target.value), 'aria-invalid': !!fields[name],
        'aria-describedby': fields[name] ? name + '-error' : undefined,
      })}
      {fields[name] && <small className="field-error" id={name + '-error'}>{fields[name]}</small>}
    </label>;
  }

  return <>
    <PageTitle tools={<span className="secondary">Updates via {feed.toLowerCase()}</span>}>Production</PageTitle>
    <section className="summaries" aria-label="Station readings">
      <Summary name="Station state" hint={`Controller · ${modes[currentMode]}`}>{pacing.paused?'Paused':label(phase)}</Summary>
      <Summary name="Measured / target" hint="Station scale · g">{n(latest?.measured_net_g)} / {n(target)}</Summary>
      <Summary name="Batch progress" hint={active ? 'Completed fills' : 'No active batch'}>
        {active && station?.batch_size ? `${displayedCount} / ${station.batch_size}` : '—'}
      </Summary>
      <Summary name="Latest reference error" hint={latestFill ? 'Synthetic reference balance' : 'Awaiting completed fill'}>
        {latestFill?.error_g != null ? `${signed(latestFill.error_g)} g` : '—'}
      </Summary>
    </section>
    <div className="live-grid">
      <section className="panel card mass-card" aria-labelledby="mass-heading">
        <header className="section-heading"><div><h2 id="mass-heading">Live mass</h2><p>Filtered net mass from the simulated station scale</p></div>
          <span className={'tag ' + (ready ? 'success' : 'warning')}>{ready ? 'Station connected' : 'Last known data'}</span></header>
        <MassChart live stop={latest?.stop_time_s} points={points} target={target} tolerance={station?.tolerance_g || 1}/>
        <div className="process" aria-label="Bottle and filling status">
          <a className="button" href="#overview">View 3D</a>
          <div><span>Process</span><strong>{label(phase)}</strong></div>
          <div><span>Pump</span><strong>{ready ? ((active ? latest?.pump_on ?? station?.payload?.pump_on : station?.payload?.pump_on) ? 'On' : 'Off') : 'Unknown'}</strong></div>
          <div><span>Estimated flow</span><strong>{n(active ? latest?.flow_estimate_g_s : null)} g/s</strong></div>
          <div><span>Simulated time</span><strong>{n(latest?.sim_time_s, 1)} s</strong></div>
          {currentMode === 'ml' && <div><span>Predicted residual</span><strong>{n(latest?.prediction_g)} g</strong></div>}
        </div>
        {active && latest?.anomaly && <AnomalyStatus anomaly={latest.anomaly} />}
      </section>
      <section className="panel card controls" aria-labelledby="batch-heading">
        <header className="section-heading"><div><h2 id="batch-heading">Batch configuration</h2><p>One batch at a time · tolerance ±1 g</p></div></header>
        <form onSubmit={event => {event.preventDefault(); send('start_batch');}}>
          <fieldset disabled={!!active || !!pending.start_batch} className="config-fields">
            <legend className="sr-only">Batch settings</legend>
            {field('target_g', 'Target mass (g)', <input type="number" min="20" max="200" step="0.01" required/>)}
            {field('batch_size', 'Batch size', <input type="number" min="1" max="100" step="1" required/>)}
            {field('controller', 'Controller', <select>{Object.entries(modes).map(([id, name]) =>
              <option key={id} value={id} disabled={id === 'ml' && !models.length}>{name}{id === 'ml' && !models.length ? ' (unavailable)' : ''}</option>)}</select>)}
            {field('scenario_id', 'Scenario', <select>{Object.entries(scenarioOptions).map(([id, name]) =>
              <option key={id} value={id}>{name}</option>)}</select>)}
            {currentMode === 'ml' && field('model_id', 'Registered model', <select>{models.map(model =>
              <option key={model.id} value={model.id}>{model.metadata?.selected_name || model.id}</option>)}</select>)}
          </fieldset>
          {form.controller === 'ml' && form.scenario_id === 'delayed_noisy' &&
            <p className="notice warning">Stress scenario is outside the model’s training range.</p>}
          <button className="primary wide" disabled={!ready || !!active || !!faultJob || !!pending.start_batch}>Start batch</button>
        </form>
        <div className="run-actions">
          <button disabled={!pacing.enabled} onClick={pacing.toggle}>{pacing.paused?'Resume':'Pause'}</button>
          <select aria-label="Production speed" disabled={!pacing.enabled} value={pacing.speed} onChange={e=>pacing.setSpeed(Number(e.target.value))}>
            {[.5,1,2].map(v=><option value={v} key={v}>{v}× speed</option>)}
          </select>
          <button disabled={!running || !!pending.stop_after_current || !!pending.abort} onClick={() => send('stop_after_current')}>Stop after current</button>
          <button className="danger-button" disabled={!running || !!pending.abort} onClick={() => send('abort')}>Abort run</button>
        </div>
        {pacing.error&&<p className="notice danger" role="alert">{pacing.error}</p>}
        {!ready && <p className="notice warning">Station data is {connection.toLowerCase()}. Remote abort cannot be guaranteed during a disconnect.</p>}
        {issue && <p className="notice danger" role="alert">{issue}</p>}
        {faultCode && <p className="notice danger" role="alert">{faultLabel(faultCode)} {faultJob && ready &&
          <button onClick={() => send('reset_fault')} disabled={!!pending.reset_fault}>Reset fault</button>}</p>}
        {message && <p className={'notice ' + (failed ? 'danger' : 'info')} role={failed ? 'alert' : 'status'}>{message}</p>}
        <details className="fault-demo">
          <summary>Fault demonstration</summary>
          <p>Start a Fault demonstration batch, then inject a fault while the simulated pump is running.</p>
          <label className="field">Fault type<select value={fault} onChange={event => setFault(event.target.value)}>
            <option value="no_flow">No flow</option><option value="sensor_timeout">Sensor timeout</option>
            <option value="settle_timeout">Settle timeout</option>
            <option value="partial_clog">Partial clog (AI detects)</option><option value="noise_burst">Scale noise burst (AI detects)</option>
          </select></label>
          <label className="field">Duration (simulated s)<input type="number" min="1" max="30" value={duration} onChange={event => setDuration(event.target.value)} /></label>
          <button disabled={!running || !faultScenario || !!pending.inject_fault || Number(duration) < 1 || Number(duration) > 30}
            onClick={() => send('inject_fault')}>Inject fault</button>
        </details>
      </section>
    </div>
    <section className="panel card recent">
      <header className="section-heading"><div><h2>Recent fills</h2><p>Completed and interrupted simulated attempts</p></div>
        <a href="#history">View fill history</a></header>
      <FillTable rows={recent} />
    </section>
  </>;
}
