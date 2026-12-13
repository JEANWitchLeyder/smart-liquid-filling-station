import React, {useEffect, useState} from 'react';
import {api, faultLabel, label, modes, n, signed, time} from './api.js';
import {PageTitle} from './UI.jsx';
import {MassChart} from './Charts.jsx';

const columns = [
  ['id', 'Fill ID'], ['mode', 'Controller'], ['target_g', 'Target (g)'], ['reference_net_g', 'Reference (g)'],
  ['error_g', 'Error (g)'], ['status', 'Status'], ['cycle_duration_s', 'Cycle (s)'],
];

export function FillTable({rows, onOpen}) {
  const [sort, setSort] = useState(null);
  const ordered = sort ? [...rows].sort((a, b) => {
    const x = a[sort.key], y = b[sort.key];
    if (x == null) return y == null ? 0 : 1;
    if (y == null) return -1;
    return sort.direction * (typeof x === 'number' ? x - y : String(x).localeCompare(String(y)));
  }) : rows;
  if (!rows.length) return <p className="empty">No fills to show. Start a batch in Production or change the history filters.</p>;
  return <div className="table-scroll" tabIndex="0" aria-label="Simulated fill records">
    <table><thead><tr>{columns.map(([key, name]) =>
      <th key={key} scope="col" aria-sort={sort?.key === key ? (sort.direction === 1 ? 'ascending' : 'descending') : 'none'}>
        <button className="sort" onClick={() => setSort({key, direction: sort?.key === key ? -sort.direction : 1})}>
          {name} {sort?.key === key && (sort.direction === 1 ? '↑' : '↓')}
        </button>
      </th>)}</tr></thead>
      <tbody>{ordered.map(row => <tr key={row.id}>
        <td>{onOpen ? <button className="text-button mono" onClick={() => onOpen(row)} aria-label={`Open fill ${row.id}`}>{row.id.slice(0, 8)}</button> :
          <a className="mono" href={`#history/${row.id}`} aria-label={`Open fill ${row.id}`}>{row.id.slice(0, 8)}</a>}</td>
        <td>{modes[row.mode]}</td><td>{n(row.target_g)}</td><td>{n(row.reference_net_g)}</td>
        <td>{signed(row.error_g)}</td>
        <td><span className={'tag ' + (row.status === 'completed' ? (row.within_tolerance ? 'success' : 'warning') : 'danger')}>
          {row.status === 'completed' ? (row.within_tolerance ? 'Within tolerance' : 'Out of tolerance') : label(row.status)}</span></td>
        <td>{n(row.cycle_duration_s)}</td>
      </tr>)}</tbody>
    </table>
  </div>;
}

function FillDetails({id, close}) {
  const [record, setRecord] = useState(null);
  const [trace, setTrace] = useState(null);
  const [truth, setTruth] = useState(null);
  const [error, setError] = useState('');
  useEffect(() => {
    let alive = true;
    Promise.all([api('/fills/' + id), api(`/fills/${id}/trace`)]).then(([row, graph]) => {
      if (alive) {setRecord(row); setTrace(graph);}
    }).catch(err => alive && setError(err.message));
    return () => {alive = false;};
  }, [id]);
  return <section className="panel card">
    <header className="section-heading"><div><h2>Fill details</h2><p className="mono">{id}</p></div>
      <button onClick={close}>Close details</button></header>
    {error && <p className="notice danger" role="alert">{error}</p>}
    {record && <>
      <dl className="facts">
        <div><dt>Controller</dt><dd>{modes[record.mode]}</dd></div>
        <div><dt>Status</dt><dd>{label(record.status)}</dd></div>
        <div><dt>Settled station scale</dt><dd>{n(record.settled_sensor_g)} g</dd></div>
        <div><dt>Synthetic reference balance</dt><dd>{n(record.reference_net_g)} g</dd></div>
        <div><dt>Cutoff reading</dt><dd>{n(record.detail?.stop_measured_g)} g</dd></div>
        <div><dt>Fault</dt><dd>{faultLabel(record.fault_code)}</dd></div>
        <div><dt>Prediction / fallback</dt><dd>{n(record.detail?.prediction_g)} g · {label(record.model_fallback)}</dd></div>
        <div><dt>Recorded · Asia/Taipei</dt><dd>{time(record.finished_at)}</dd></div>
      </dl>
      <MassChart points={trace?.trace || []} target={record.target_g} stop={trace?.detail?.stop_time_s}/>
      <details onToggle={async event => {
        if (event.currentTarget.open && !truth) {
          try {setTruth(await api(`/fills/${id}/evaluator`));} catch (err) {setError(err.message);}
        }
      }}><summary>Evaluator details</summary>
        <p>Simulator ground truth · {n(truth?.true_net_g)} g</p>
      </details>
    </>}
  </section>;
}

export function History({selected}) {
  const [filter, setFilter] = useState({job_id: '', mode: '', status: ''});
  const [query, setQuery] = useState('');
  const [rows, setRows] = useState([]);
  const [cursor, setCursor] = useState(null);
  const [waiting, setWaiting] = useState(false);
  const [error, setError] = useState('');
  async function load(params, next, alive = () => true) {
    setWaiting(true);
    setError('');
    try {
      const data = await api('/fills?' + params + (next ? '&cursor=' + next : ''));
      if (alive()) { setRows(old => next ? [...old, ...data.items] : data.items); setCursor(data.next_cursor); }
    } catch (err) {
      if (alive()) setError(err.message);
    } finally {
      if (alive()) setWaiting(false);
    }
  }
  useEffect(() => {
    let active = true;
    load(query, null, () => active);
    return () => {active = false;};
  }, [query]);

  return <>
    <PageTitle>Fill history</PageTitle>
    {selected && <FillDetails key={selected} id={selected} close={() => {window.location.hash = 'history';}}/>}
    <section className="panel card">
      <header className="section-heading"><div><h2>Recorded fills</h2></div><a className="button" href={`/api/fills/export?${query}`}>Export filtered CSV</a></header>
      <form className="filters" onSubmit={event => {
        event.preventDefault();
        setQuery(new URLSearchParams(Object.entries(filter).filter(([, value]) => value)).toString());
      }}>
        <label className="field">Job ID<input value={filter.job_id} onChange={e => setFilter({...filter, job_id: e.target.value.trim()})} placeholder="All jobs"/></label>
        <label className="field">Controller<select value={filter.mode} onChange={e => setFilter({...filter, mode: e.target.value})}>
          <option value="">All controllers</option>{Object.entries(modes).map(([key, name]) => <option key={key} value={key}>{name}</option>)}
        </select></label>
        <label className="field">Status<select value={filter.status} onChange={e => setFilter({...filter, status: e.target.value})}>
          <option value="">All statuses</option>{['completed', 'fault', 'aborted', 'interrupted'].map(key => <option key={key} value={key}>{label(key)}</option>)}
        </select></label>
        <button>Apply filters</button>
      </form>
      {error && <p className="notice danger" role="alert">{error}</p>}
      <FillTable rows={rows} onOpen={row => {window.location.hash = 'history/' + row.id;}}/>
      {cursor && <button className="extra" disabled={waiting} onClick={() => load(query, cursor)}>Load more</button>}
      {waiting && <p role="status">Loading fills…</p>}
    </section>
  </>;
}
