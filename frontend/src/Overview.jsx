import React, {lazy, memo, Suspense, useEffect, useState} from 'react';
import {api, label, modes, n} from './api.js';
import {MassChart} from './Charts.jsx';
import {Action, Dialog, Icon, PageTitle, Panel, useExpand} from './UI.jsx';
import {ControllerPerformance, Ranking} from './Performance.jsx';
import {usePacing} from './stationActions.js';

const StationScene = lazy(() => import('./comparison/StationScene.jsx'));
const symbols = {Pass: '✓', Overfill: '+', Underfill: '−', Fault: '×', Aborted: '–', Interrupted: '!'};

const QualityMatrix = memo(function QualityMatrix({rows}) {
  return (
    <Panel title="Recent fills">
      <div className="legend">
        <span>
          <i className="dot pass" />
          Pass
        </span>
        <span>
          <i className="dot" />
          Miss
        </span>
        <span>× Fault</span>
      </div>
      {rows.length ? (
        <div className="matrix">
          <span />
          {[1, 2, 3, 4, 5].map((i) => (
            <span key={i}>0{i}</span>
          ))}
          {[0, 5]
            .filter((i) => rows[i])
            .map((i) => (
              <React.Fragment key={i}>
                <span>
                  {String(i + 1).padStart(2, '0')}–{String(Math.min(rows.length, i + 5)).padStart(2, '0')}
                </span>
                {rows.slice(i, i + 5).map((row) => {
                  const status =
                    row.status === 'completed'
                      ? row.within_tolerance
                        ? 'Pass'
                        : row.error_g > 0
                          ? 'Overfill'
                          : 'Underfill'
                      : label(row.status);
                  const title =
                    status +
                    ' · ' +
                    row.id.slice(0, 8) +
                    (row.reference_net_g == null ? '' : ' · ' + n(row.reference_net_g) + ' g');
                  return (
                    <a
                      href={'#history/' + row.id}
                      key={row.id}
                      className={'cell ' + status}
                      aria-label={title}
                      title={title}
                    >
                      {symbols[status]}
                    </a>
                  );
                })}
              </React.Fragment>
            ))}
        </div>
      ) : (
        <p>No recorded bottles</p>
      )}
      <p>Last {rows.length} records · Newest first</p>
    </Panel>
  );
});

const Performance = memo(function Performance() {
  const [rows, set] = useState(null);
  useEffect(() => {
    let active = true;
    api('/experiments')
      .then(async (items) => {
        const run = items.length ? await api('/experiments/' + items[0].id) : null;
        const data = run?.manifest.summaries.filter((r) => r.scenario === 'all') || [];
        if (active)
          set(
            Object.keys(modes)
              .map((mode) => data.find((row) => row.mode === mode))
              .filter(Boolean),
          );
      })
      .catch(() => {
        if (active) set([]);
      });
    return () => {
      active = false;
    };
  }, []);
  return (
    <div className="bottom">
      {rows?.length ? (
        <>
          <Ranking rows={rows} />
          <ControllerPerformance rows={rows} />
        </>
      ) : (
        <Panel title="Controller performance">
          <p>{rows ? 'No stored experiment available' : 'Loading experiment…'}</p>
        </Panel>
      )}
    </div>
  );
});

// Idle replay uses recorded simulator samples, including their original timestamps.
// The first live job supersedes replay immediately.
function useRecording(id, speed) {
  const [data, setData] = useState(null);
  const [index, seek] = useState(0);
  const [playing, play] = useState(false);
  const [initial, setInitial] = useState(true);
  const [loadError, fail] = useState('');
  useEffect(() => {
    let active = true;
    setData(null);
    play(false);
    setInitial(true);
    fail('');
    if (id)
      api('/fills/' + id + '/trace')
        .then((value) => {
          if (!active) return;
          setData(value);
          const frames = value.trace || [];
          const settled = frames.findLastIndex((p) => p[2] === 'SETTLING');
          seek(settled >= 0 ? settled : Math.max(0, frames.length - 1));
        })
        .catch((err) => {
          if (active) fail(err.message);
        });
    return () => {
      active = false;
    };
  }, [id]);
  const points = data && data.id === id ? data.trace || [] : [];
  const point = points[index];
  const visual = data?.detail?.visual_trace?.[index];
  useEffect(() => {
    if (!playing) return;
    const next = points[index + 1];
    if (!next || !point) {
      play(false);
      return;
    }
    const timer = setTimeout(() => seek(index + 1), (1000 * (next[0] - point[0])) / speed);
    return () => clearTimeout(timer);
  }, [playing, points, index, speed, point]);
  const sample =
    point && visual
      ? {
          bottle_id: id,
          measured_net_g: point[1],
          stage: point[2] === 'SETTLING' && visual[1] > 0.05 ? 'RESIDUAL_FLOW' : point[2],
          stage_elapsed_s: visual[2],
          pump_on: point[3],
          visualization: {true_liquid_g: visual[0], simulated_flow_g_s: visual[1]},
        }
      : null;
  return {
    points,
    point,
    sample,
    loadError,
    loading: !!id && !data && !loadError,
    stop: data?.detail?.stop_time_s,
    index,
    playing,
    toggle: () => {
      if (!playing && (index >= points.length - 1 || initial)) seek(0);
      setInitial(false);
      play(!playing);
    },
    seek: (value) => {
      setInitial(false);
      play(false);
      seek(value);
    },
  };
}
export default function Overview({live, camera}) {
  const {station, latest, recent, connection} = live;
  const [dialog, setDialog] = useState('');
  const [band, setBand] = useState(true);
  const [speed, setSpeed] = useState(1);
  const active = !!station?.active_job_id;
  const last = recent[0];
  const recording = useRecording(!active ? last?.id : null, speed);
  const pacing = usePacing(live);
  const full = useExpand();
  const points = active ? live.points : recording.points;
  const cursor = active ? points.at(-1) : recording.point;
  const target = active ? station.target_g : last?.target_g;
  const stage = active ? latest?.visualization?.stage : recording.sample?.stage || cursor?.[2];
  const sample = active
    ? latest?.visualization
      ? {...latest, ...latest.visualization, bottle_id: latest.fill_id}
      : null
    : recording.sample;
  const paused = active ? pacing.paused : !recording.playing;
  const pump = active ? latest?.pump_on : cursor?.[3];
  const stop = active ? latest?.stop_time_s : recording.stop;
  const stale = active && connection !== 'Connected';
  const expand = (
    <Action
      icon="expand"
      className="outline"
      title={full.expanded ? 'Exit fullscreen' : 'Expand machine'}
      onClick={full.toggle}
    />
  );
  return (
    <>
      <PageTitle
        tools={
          <div className="tools">
            {!full.expanded && expand}
            <select
              aria-label="Playback speed"
              disabled={active ? !pacing.enabled : !recording.sample}
              value={active ? pacing.speed : speed}
              onChange={(event) => (active ? pacing.setSpeed : setSpeed)(Number(event.target.value))}
            >
              {[0.5, 1, 2].map((v) => (
                <option value={v} key={v}>
                  {v}× speed
                </option>
              ))}
            </select>
            <button className="outline" onClick={() => setDialog('Chart settings')}>
              <Icon name="tune" />
              Tune charts
            </button>
          </div>
        }
      >
        Production Control
      </PageTitle>
      {station?.payload?.fault_job_id && (
        <p className="notice warning">
          Station fault · <a href="#live">Open Production to reset</a>
        </p>
      )}
      <div className="dashboard">
        <div className="left">
          <div className="top">
            <Panel
              title="Filling cycle"
              tools={
                <div className="legend">
                  <span>
                    <i className="dot target" />
                    Target
                  </span>
                  <span>
                    <i className="dot" />
                    Measured mass
                  </span>
                </div>
              }
            >
              {target ? (
                <MassChart compact live points={points} target={target} stop={stop} cursor={cursor} band={band} />
              ) : (
                <p>Start a batch in Production.</p>
              )}
              <p>
                {active ? 'Live simulation' : 'Recorded simulation'}
                {target ? ' · ' + target + ' g target · ±1 g tolerance' : ''}
              </p>
            </Panel>
            <QualityMatrix rows={recent} />
          </div>
          <Performance />
        </div>
        <section ref={full.ref} className={'panel edge machine' + (full.expanded ? ' expanded' : '')}>
          <header className="section-heading">
            {recording.loading ? (
              <small>Loading trace…</small>
            ) : active || recording.sample ? (
              <button disabled={active && !pacing.enabled} onClick={active ? pacing.toggle : recording.toggle}>
                {active && pacing.pending ? 'Waiting…' : paused ? (active ? 'Resume' : 'Play') : 'Pause'}
              </button>
            ) : (
              <a className="button" href="#live">
                Set up
              </a>
            )}
            {full.expanded && expand}
            <button className="primary" onClick={() => setDialog('Station details')}>
              Details
            </button>
          </header>
          <Suspense fallback={<p>Loading station…</p>}>
            <StationScene
              single
              cameraReset={camera}
              config={{target_g: target}}
              stations={{single: sample}}
              freeze={stale || paused}
            />
          </Suspense>
          {(pacing.error || recording.loadError || stale || live.issue) && (
            <p role="alert" className="warning">
              {pacing.error || recording.loadError || live.issue || 'Stale · Last known reading'}
            </p>
          )}
          <div className="section-heading">
            <span>
              {active && paused ? 'Paused · ' : ''}
              {label(stage || station?.state)}
            </span>
            <small>
              <i className={'dot ' + (pump ? '' : 'pass')} />
              Pump {stale || pump == null ? 'unknown' : pump ? 'on' : 'off'}
            </small>
          </div>
          <div className="mass" data-testid="scale">
            {n(cursor?.[1])} <span>g</span>
          </div>
          <div className="section-heading">
            <small>
              {full.expanded ? 'Simulated · ' : ''}
              {active ? 'Live' : 'Recorded'} · {n(cursor?.[0])} s
            </small>
            <small>Drag to rotate</small>
          </div>
          {dialog === 'Station details' && (
            <Dialog title={dialog} close={() => setDialog('')}>
              <p>
                {active ? 'Live station' : 'Recorded fill'} · {modes[active ? station.mode : last?.mode] || 'Idle'} ·
                Simulated
              </p>
              <p>
                {target || '—'} g target · ±1 g tolerance · {n(stop)} s cutoff
              </p>
              <p>
                Measured {n(cursor?.[1])} g · {label(stage)} · Pump {pump == null ? 'unknown' : pump ? 'on' : 'off'}
              </p>
              <div className="tools">
                <a className="button primary" href="#live">
                  Production
                </a>
                {!active && last && <a href={'#history/' + last.id}>Open fill record</a>}
              </div>
            </Dialog>
          )}
        </section>
      </div>
      {dialog === 'Chart settings' && (
        <Dialog title={dialog} close={() => setDialog('')}>
          <label>
            <input type="checkbox" checked={band} onChange={(e) => setBand(e.target.checked)} /> Show tolerance band
          </label>
          {!active && recording.sample && (
            <label className="field">
              Recorded cycle · {n(cursor?.[0])} s
              <input
                type="range"
                value={recording.index}
                min="0"
                max={points.length - 1}
                onChange={(e) => recording.seek(Number(e.target.value))}
              />
            </label>
          )}
        </Dialog>
      )}
    </>
  );
}
