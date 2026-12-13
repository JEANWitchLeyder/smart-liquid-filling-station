import React from 'react';
import {modes, n} from './api.js';
import {Icon, Panel} from './UI.jsx';

const names = {timer: 'Timer', fixed: 'Fixed', adaptive: 'Adaptive', ml: 'ML'};
export function Ranking({rows, metric = 'mae_g', title = 'Mean absolute error', unit = 'g'}) {
  const max = Math.max(0.001, ...rows.map((row) => row[metric] || 0));
  return (
    <Panel className="edge" title={title} tools={<small>{unit}</small>}>
      <div className="ranking">
        {rows.map((row) => (
          <div className="bar" key={row.mode} title={modes[row.mode]}>
            <span>{names[row.mode]}</span>
            <i>
              <b style={{width: ((row[metric] || 0) * 100) / max + '%'}} />
            </i>
            <span>{n(row[metric])}</span>
          </div>
        ))}
      </div>
      <p>Lower is better</p>
    </Panel>
  );
}
export function ControllerPerformance({rows}) {
  const same = rows.every((row) => row.scheduled === rows[0].scheduled);
  return (
    <Panel
      title="Within tolerance"
      tools={
        <a className="round" href="#experiments" aria-label="Open experiments">
          <Icon name="arrow" />
        </a>
      }
    >
      <div className="units">
        {rows.map((row) => (
          <div className="unit" key={row.mode} title={modes[row.mode] + ' · successful / scheduled'}>
            <span>{names[row.mode]}</span>
            <small>
              {row.within_tolerance} / {row.scheduled}
            </small>
            <strong className={row.successful_attempt_rate === 0 ? 'low' : ''}>
              {row.successful_attempt_rate == null ? '—' : n(100 * row.successful_attempt_rate, 1) + '%'}
            </strong>
          </div>
        ))}
      </div>
      <p>{same ? rows[0]?.scheduled + ' simulated attempts per controller' : 'Successful / scheduled'} · Experiment</p>
    </Panel>
  );
}
