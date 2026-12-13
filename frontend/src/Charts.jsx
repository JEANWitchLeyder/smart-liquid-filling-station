import React, {useEffect, useId, useRef, useState} from 'react';
import {modes, n} from './api.js';

function useChartWidth() {
  const ref = useRef(null);
  const [width, setWidth] = useState(640);
  useEffect(() => {
    const observer = new ResizeObserver(([entry]) => setWidth(Math.max(230, Math.floor(entry.contentRect.width))));
    observer.observe(ref.current);
    return () => observer.disconnect();
  }, []);
  return [ref, width];
}

function ticks(low, high, desired) {
  const approximate = (high - low) / desired;
  const power = 10 ** Math.floor(Math.log10(approximate));
  const spacing = [1, 2, 2.5, 5, 10].find((m) => power * m >= approximate) * power;
  const values = [];
  for (let v = Math.ceil(low / spacing) * spacing; v <= high + 0.00001; v += spacing) {
    values.push(Number(v.toFixed(3)));
  }
  return values;
}

export function MassChart({points, target, tolerance = 1, stop, live = false, band = true, cursor, compact = false}) {
  const [ref, w] = useChartWidth();
  const [hover, setHover] = useState(null);
  const title = useId();
  const h = 236,
    left = 43,
    right = w - 18,
    top = 14,
    bottom = 207;
  const valid = points.filter((p) => Number.isFinite(p[1]));
  const masses = valid.map((row) => row[1]);
  const lo = Math.min(0, target - tolerance, ...masses);
  const hi = Math.max(5, target + tolerance, ...masses) * 1.06;
  const end = Math.max(live ? 10 : 1, points.at(-1)?.[0] || 0, stop || 0);
  const start = Math.max(0, end - 60);
  const x = (v) => left + ((v - start) * (right - left)) / (end - start);
  const y = (v) => bottom - ((v - lo) * (bottom - top)) / (hi - lo);
  const segments = [];
  let last = null;
  for (const [t, g] of points) {
    if (!Number.isFinite(g)) {
      last = null;
      continue;
    }
    if (last == null || t - last > 0.31) segments.push([]);
    segments.at(-1).push([x(t), y(g)]);
    last = t;
  }
  const point = cursor || valid.at(-1);
  const tip =
    hover == null
      ? null
      : valid.reduce((a, p) => (!a || Math.abs(p[0] - hover) < Math.abs(a[0] - hover) ? p : a), null);
  const tipLeft = tip ? Math.max(0, Math.min((100 * x(tip[0])) / w, 100 - 15200 / w)) : 0;
  return (
    <figure className={'chart ' + (compact ? 'compact' : '')} ref={ref}>
      <svg
        role="img"
        aria-labelledby={title}
        viewBox={`0 0 ${w} ${h}`}
        preserveAspectRatio="none"
        onPointerMove={(e) => {
          const box = e.currentTarget.getBoundingClientRect();
          setHover(start + ((((e.clientX - box.left) * w) / box.width - left) * (end - start)) / (right - left));
        }}
        onPointerLeave={() => setHover(null)}
      >
        <title id={title}>
          {point
            ? 'Simulated scale · ' + n(point[1]) + ' grams at ' + n(point[0]) + ' seconds'
            : 'Waiting for scale readings'}
        </title>
        <defs>
          <linearGradient id={title + 'area'} x2="0" y2="1">
            <stop stopColor="var(--red)" stopOpacity=".24" />
            <stop offset="1" stopColor="var(--red)" stopOpacity="0" />
          </linearGradient>
        </defs>
        {ticks(lo, hi, 5).map((t) => (
          <g key={t}>
            <line className="gridline" x1={left} x2={right} y1={y(t)} y2={y(t)} />
            <text x={left - 10} y={y(t) + 4} textAnchor="end">
              {t} g
            </text>
          </g>
        ))}
        {band && (
          <rect
            x={left}
            y={y(target + tolerance)}
            width={right - left}
            height={y(target - tolerance) - y(target + tolerance)}
            fill="#ffffff24"
          />
        )}
        <line className="target-line" x1={left} x2={right} y1={y(target)} y2={y(target)} />
        {ticks(start, end, w < 370 ? 4 : 6).map((t) => (
          <text key={t} x={x(t)} y="230" textAnchor="middle">
            {t} s
          </text>
        ))}
        {segments.map((segment, i) => {
          const path = 'M' + segment.map(([a, b]) => a.toFixed(1) + ',' + b.toFixed(1)).join(' L');
          return (
            <g key={i}>
              <path d={path + ' V' + bottom + ' H' + segment[0][0] + ' Z'} fill={'url(#' + title + 'area)'} />
              <path d={path} stroke="var(--red)" fill="none" strokeWidth="2.5" strokeLinejoin="round" />
            </g>
          );
        })}
        {stop != null && (
          <g>
            <line className="stop-line" x1={x(stop)} x2={x(stop)} y1={top} y2={bottom} />
            <text
              x={x(stop) + (x(stop) > w / 2 ? -6 : 6)}
              y={bottom - 10}
              textAnchor={x(stop) > w / 2 ? 'end' : 'start'}
            >
              Cutoff
            </text>
          </g>
        )}
        {point && (
          <g>
            <line className="cursor" x1={x(point[0])} x2={x(point[0])} y1={top} y2={bottom} />
            {Number.isFinite(point[1]) && (
              <circle cx={x(point[0])} cy={y(point[1])} r="5" fill="var(--card)" stroke="var(--red)" strokeWidth="3" />
            )}
          </g>
        )}
        {tip && <circle cx={x(tip[0])} cy={y(tip[1])} r="4" fill="white" />}
        {!valid.length && (
          <text x={w / 2} y="120" textAnchor="middle">
            Waiting for sensor readings
          </text>
        )}
      </svg>
      {tip && (
        <div className="tooltip" style={{left: tipLeft + '%'}}>
          {n(tip[0])} s · {n(tip[1])} g
        </div>
      )}
      {!compact && (
        <figcaption className="legend">
          <span>
            <i className="dot" />
            Measured mass
          </span>
          <span>
            <i className="dot target" />
            Target {n(target)} g ±{tolerance} g
          </span>
        </figcaption>
      )}
    </figure>
  );
}

export function ErrorChart({points, tolerance}) {
  const [ref, w] = useChartWidth();
  const title = useId();
  const h = 229,
    l = w < 400 ? 84 : 127,
    r = w - 20;
  const max = Math.max(tolerance * 1.25, ...points.map((p) => Math.abs(p.error_g))) * 1.03;
  const modeList = Object.keys(modes);
  const shorter = {timer: 'Timer', fixed: 'Fixed', adaptive: 'Adaptive', ml: 'ML'};
  const x = (g) => l + ((r - l) * (g + max)) / (2 * max);
  const colors = {nominal: '#f2f2f4', flow_shift: '#ff544a', delayed_noisy: '#f1b269'};
  return (
    <figure className="chart" ref={ref}>
      <svg viewBox={`0 0 ${w} ${h}`} role="img" aria-labelledby={title}>
        <title id={title}>
          {points.length} completed simulated fills, plotted by signed reference error. Exact values are in the raw CSV.
        </title>
        <rect x={x(-tolerance)} y="18" width={x(tolerance) - x(-tolerance)} height="155" fill="#ffffff15" />
        <line className="target-line" x1={x(0)} x2={x(0)} y1="18" y2="174" />
        {modeList.map((mode, index) => {
          const y = 40 + index * 39;
          return (
            <g key={mode}>
              <text x="1" y={y + 4}>
                {w < 400 ? shorter[mode] : modes[mode]}
              </text>
              <line className="gridline" x1={l} x2={r} y1={y} y2={y} />
              {points
                .filter((p) => p.mode === mode)
                .map((p, i) => (
                  <circle
                    key={p.id}
                    cx={x(p.error_g)}
                    cy={y + ((i * 13) % 23) - 11}
                    r="3.2"
                    fill={colors[p.scenario]}
                    fillOpacity=".72"
                  >
                    <title>
                      {p.scenario}, block {p.block}, fill {p.ordinal}: {n(p.error_g)} g
                    </title>
                  </circle>
                ))}
            </g>
          );
        })}
        {ticks(-max, max, w < 400 ? 4 : 8).map((t) => (
          <text key={t} x={x(t)} y="193" textAnchor="middle">
            {t}
          </text>
        ))}
        <text x={(l + r) / 2} y="219" textAnchor="middle">
          Reference mass − target (g)
        </text>
      </svg>
      <figcaption className="legend">
        <span>
          <i className="legend-area" /> Within tolerance
        </span>
        {Object.entries(colors)
          .filter(([scenario]) => points.some((p) => p.scenario === scenario))
          .map(([key, color]) => (
            <span key={key}>
              <i className="legend-dot" style={{background: color}} />
              {{nominal: 'Nominal', flow_shift: 'Flow shift', delayed_noisy: 'Delayed and noisy'}[key]}
            </span>
          ))}
      </figcaption>
    </figure>
  );
}
