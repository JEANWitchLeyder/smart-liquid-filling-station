import React, {useState, useEffect} from 'react';
import {createRoot} from 'react-dom/client';
import StationScene from '../src/comparison/StationScene.jsx';
import ComparisonChart from '../src/comparison/ComparisonChart.jsx';
import {STAGES} from '../src/comparison/data.js';
import {Icon, PageTitle} from '../src/UI.jsx';
import {modes, n, signed} from '../src/api.js';
import '@fontsource-variable/ibm-plex-sans/index.css';
import '@fontsource/ibm-plex-mono/400.css';
import '@fontsource/ibm-plex-mono/500.css';
import '../src/style.css';
import '../src/comparison/comparison.css';
import './replay.css';

const repo = 'https://github.com/JEANWitchLeyder/smart-liquid-filling-station';
const scenarios = {nominal: 'Nominal', flow_shift: 'Flow shift', delayed_noisy: 'Delayed and noisy'};
async function read(file) {
  const response = await fetch('./' + file + '.json');
  if (!response.ok) throw Error('Trace unavailable');
  return response.json();
}
function sample(record, t, key) {
  const frame = record.frames.findLast(f => f[0] <= t) || record.frames[0];
  const [, measured_net_g, pump_on, stage, stage_elapsed_s, true_liquid_g, simulated_flow_g_s] = frame;
  return {bottle_id: key, stage, stage_elapsed_s, measured_net_g, pump_on,
    visualization: {true_liquid_g, simulated_flow_g_s}};
}
function Playback({records, mode, trial}) {
  const [playing, play] = useState(false);
  const [speed, rate] = useState(1);
  const pair = {conventional: records[mode], ml: records.ml};
  const duration = Math.max(pair.conventional.cycle, pair.ml.cycle);
  const [time, seek] = useState(duration * .55);
  useEffect(() => {
    if (!playing) return;
    const start = performance.now() - time * 1000 / speed;
    const timer = setInterval(() => {
      const t = Math.min(duration, (performance.now() - start) * speed / 1000);
      seek(t);
      if (t >= duration) play(false);
    }, 50);
    return () => clearInterval(timer);
  }, [playing, speed, duration]);
  const stations = {}, series = {};
  for (const [side, record] of Object.entries(pair)) {
    stations[side] = sample(record, time, side);
    series[side] = record.frames.filter(f => f[0] <= time).map(f => f.slice(0, 2));
  }
  return <div className="replay-grid">
    <section className="stations panel card">
      <StationScene stations={stations} freeze={!playing} config={{target_g: 80}}/>
      <div className="players">{Object.entries(stations).map(([side, s]) =>
        <div key={side}><h3>{side === 'ml' ? modes.ml : modes[mode]}</h3>
          <strong>{n(s.measured_net_g)} g</strong><p>{STAGES[s.stage]} · Pump {s.pump_on ? 'on' : 'off'}</p>
        </div>)}</div>
      <div className="transport">
        <button className="primary" onClick={() => {if (time >= duration) seek(0); play(!playing);}}>
          {playing ? 'Pause' : time >= duration ? 'Replay' : 'Play'}</button>
        <button onClick={() => {play(false); seek(0);}}>Reset</button>
        <input aria-label="Playback time" type="range" min="0" max={duration} step=".01" value={time}
          onChange={e => {play(false); seek(Number(e.target.value));}}/>
        <output>{n(time,1)} / {n(duration,1)} s</output>
        <select aria-label="Speed" value={speed} onChange={e => rate(Number(e.target.value))}>
          {[.5,1,2].map(x => <option key={x} value={x}>{x}×</option>)}</select>
      </div>
      <p>Drag to rotate · Scroll to zoom · Double-click to restore the camera</p>
    </section>
    <section className="panel card">
      <h2>Scale readings</h2>
      <ComparisonChart series={series} target={80} tolerance={1} trial={trial}/>
      <h2>Recorded outcomes</h2>
      <div className="table-scroll"><table>
        <thead><tr><th>Trial {trial}</th><th>{modes[mode]}</th><th>ML</th></tr></thead>
        <tbody>{[['Pump stopped (s)','stop'],['Reference (g)','reference'],['Error (g)','error'],['Cycle (s)','cycle']].map(([title,k]) =>
          <tr key={k}><th>{title}</th>{Object.entries(pair).map(([side,row]) =>
            <td key={side}>{k === 'error' ? signed(row[k]) : n(row[k])}</td>)}</tr>)}
        </tbody></table></div>
      <p>ML predicted {n(pair.ml.prediction)} g of residual mass at cutoff. The bottles show simulated quantity. The graph shows delayed scale measurements.</p>
    </section>
  </div>;
}
function App() {
  const [scenario, change] = useState('flow_shift');
  const [trial, select] = useState(3);
  const [mode, compare] = useState('timer');
  const [data, setData] = useState(null);
  const [error, fail] = useState(false);
  const key = scenario + '-' + trial;
  useEffect(() => {
    let active = true;
    fail(false);
    Promise.all([read(key),read('study')]).then(([trace, summary]) => {
      if (active) setData({key, trace, summary});
    }).catch(() => {if (active) fail(true);});
    return () => {active = false;};
  }, [key]);
  return <div className="shell replay">
    <header className="topbar"><a className="brand" href="./"><Icon name="logo"/> Fill Lab</a>
      <span>Recorded replay · Simulated data</span><a href={repo}>GitHub ↗</a></header>
    <main><PageTitle>Paired filling replay</PageTitle>
    <div className="replay-setup">
      <label>Scenario<select value={scenario} onChange={e => change(e.target.value)}>
        {Object.entries(scenarios).map(([id,name]) => <option key={id} value={id}>{name}</option>)}</select></label>
      <label>Matched trial<select value={trial} onChange={e => select(Number(e.target.value))}>
        {Array.from({length:20}, (_,i) => <option key={i} value={i+1}>Block {1+Math.floor(i/5)} · Fill {i%5+1}</option>)}</select></label>
      <label>Compare with ML<select value={mode} onChange={e => compare(e.target.value)}>
        {['timer','fixed','adaptive'].map(m => <option value={m} key={m}>{modes[m]}</option>)}</select></label>
      <p>80 g target · ±1 g tolerance<br/>For new batches, <a href="../">open the full lab</a>.</p>
    </div>
    {error ? <p role="alert">Trace unavailable. Reload to retry.</p> : data?.key !== key ? <p>Loading recorded measurements…</p> :
      <><Playback key={key+mode} mode={mode} trial={trial} records={data.trace.records}/>
      <section className="panel card"><h2>{scenarios[scenario]} · All 20 trials per controller</h2>
        <p>{scenario === 'flow_shift' ? 'Flow drops by 20% from fill 3 in each five-fill block.' :
          scenario === 'delayed_noisy' ? 'Delays and noise exceed the training range.' : 'The nominal simulated flow is 12 g/s.'}</p>
        <div className="table-scroll"><table>
          <thead><tr><th>Controller</th><th>MAE (g)</th><th>Bias (g)</th><th>Median cycle (s)</th><th>Within ±1 g</th></tr></thead>
          <tbody>{data.summary.filter(r => r.scenario === scenario).map(r => <tr key={r.mode}>
            <th>{modes[r.mode]}</th><td>{n(r.mae_g,3)}</td><td>{signed(r.bias_g)}</td>
            <td>{n(r.median_cycle_s,3)}</td><td>{r.within_tolerance}/{r.scheduled}</td></tr>)}</tbody>
        </table></div>
        <a href={repo+'/tree/main/artifacts/evaluation'}>View all 240 simulated attempts and evaluation files ↗</a>
      </section></>}
    </main><footer>Browser replay only · No live broker or hardware <a href="./licenses.md">Software notices</a></footer>
  </div>;
}
createRoot(document.getElementById('root')).render(<App/>);
