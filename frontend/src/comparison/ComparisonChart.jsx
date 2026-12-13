import React, {useEffect, useId, useRef, useState} from 'react';
import {COLORS, SIDES} from './data.js';

export default function ComparisonChart({series, target, tolerance, trial}) {
  const ref = useRef();
  const [width, setWidth] = useState(700);
  const title = useId();
  useEffect(() => {
    const observer = new ResizeObserver(([item]) => setWidth(Math.max(250, Math.round(item.contentRect.width))));
    observer.observe(ref.current);
    return () => observer.disconnect();
  }, []);
  const data = SIDES.flatMap(side => series[side]);
  const values = data.map(point => point[1]).filter(Number.isFinite);
  const maxTime = Math.max(10, ...data.map(point => point[0]));
  const minTime = Math.max(0, maxTime - 60);
  const range = width < 450 ? maxTime - minTime > 15 ? 5 : 2.5 : maxTime - minTime > 28 ? 5 : 2;
  const minMass = Math.min(0, ...values, target - tolerance);
  const maxMass = Math.max(target + tolerance, ...values) * 1.09;
  const step = Math.max(5, Math.ceil((maxMass - minMass) / 5 / 5) * 5);
  const left = 38, right = width - 13, top = 13, bottom = 155;
  const x = t => left + (t - minTime) / (maxTime - minTime) * (right - left);
  const y = g => bottom - (g - minMass) / (maxMass - minMass) * (bottom - top);
  const massTicks = Array.from({length: Math.floor(maxMass / step) + 1}, (_, i) => i * step);
  const timeTicks = Array.from({length: Math.floor((maxTime - minTime) / range) + 1}, (_, i) => minTime + i * range);
  function path(side) {
    let last;
    return series[side].filter(([time]) => time >= minTime).map(([time, mass]) => {
      if (!Number.isFinite(mass)) {last = undefined; return '';}
      const cmd = last === undefined || time - last > .45 ? 'M' : 'L';
      last = time;
      return cmd + x(time).toFixed(1) + ',' + y(mass).toFixed(1);
    }).join(' ');
  }
  return <figure className="comparison-chart chart" ref={ref}>
    <svg viewBox={`0 0 ${width} 200`} role="img" aria-labelledby={title}>
      <title id={title}>{trial ? `Trial ${trial}. Both simulated station scales share the same time and mass axes.` : 'No comparison measurements yet.'}</title>
      <text x={left} y="11">Mass (g)</text>
      {massTicks.map(tick => <g key={tick}>
        <line className="gridline" x1={left} y1={y(tick)} x2={right} y2={y(tick)}/>
        <text x={left - 7} y={y(tick) + 4} textAnchor="end">{tick}</text>
      </g>)}
      <rect x={left} y={y(target + tolerance)} width={right - left}
        height={y(target - tolerance) - y(target + tolerance)} fill="#ffffff24"/>
      <line className="target-line" x1={left} y1={y(target)} x2={right} y2={y(target)}/>
      {SIDES.map(side => <path key={side} d={path(side)} stroke={COLORS[side]} fill="none"
        strokeWidth="2" strokeDasharray={side === 'ml' ? '5 3' : undefined}/>)}
      {!values.length && <text x={(left + right) / 2} y="95" textAnchor="middle">Waiting for paired scale readings</text>}
      {timeTicks.map(tick => <text key={tick} x={x(tick)} y="174" textAnchor="middle">{Number(tick.toFixed(1))}</text>)}
      <text x={(left + right) / 2} y="195" textAnchor="middle">Simulated seconds since bottle positioning</text>
    </svg>
    <figcaption className="legend">
      <span><i className="legend-line" style={{borderColor: COLORS.conventional}}/> Conventional scale</span>
      <span><i className="legend-line" style={{borderColor: COLORS.ml, borderTopStyle: 'dashed'}}/> ML scale</span>
      <span><i className="legend-area"/> Target ±{tolerance} g</span>
    </figcaption>
  </figure>;
}
