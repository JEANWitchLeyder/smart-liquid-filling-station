import {useEffect, useRef, useState} from 'react';
import {api, appendPoint, cloud, connectivity} from './api.js';

const kinds = ['telemetry', 'status', 'result', 'command', 'fault', 'reset_required'];

export function useStation() {
  const [station, setStation] = useState(null);
  const [latest, setLatest] = useState(null);
  const [points, setPoints] = useState([]);
  const [recent, setRecent] = useState([]);
  const [feed, setFeed] = useState('Connecting');
  const [issue, setIssue] = useState('');
  const [, refreshClock] = useState(0);
  // Rerender once when the last known heartbeat expires, not four times a second.
  useEffect(() => {
    if (!station?.last_seen_at) return;
    const deadline = Date.parse(station.last_seen_at) + 3001 - Date.now();
    if (deadline <= 0) return;
    const timer = setTimeout(() => refreshClock((v) => v + 1), deadline + 5);
    return () => clearTimeout(timer);
  }, [station?.last_seen_at]);
  const refresh = useRef(async () => {});
  const refreshFills = useRef(async () => {});

  useEffect(() => {
    let alive = true;
    let cursor = 0;
    let stream = null;
    let polling = null;
    let pollingStarted = false;
    let delayed = null;
    let stationGeneration = 0;
    let fillsGeneration = 0;

    refresh.current = async () => {
      const generation = ++stationGeneration;
      const next = await api('/station');
      if (alive && generation === stationGeneration) setStation(next);
      return next;
    };
    refreshFills.current = async () => {
      const generation = ++fillsGeneration;
      const {items} = await api('/fills?limit=10');
      if (alive && generation === fillsGeneration) setRecent(items);
    };
    function safeRefresh(fills = false) {
      refresh.current().catch((error) => alive && setIssue(error.message));
      if (fills) refreshFills.current().catch((error) => alive && setIssue(error.message));
    }
    function consume(event) {
      const {id, event_type: kind, payload, job_id: job} = event;
      if (!alive) return;
      if (kind === 'reset_required') {
        cursor = id;
        setPoints([]);
        setLatest(null);
        safeRefresh(true);
        return;
      }
      if (id <= cursor) return;
      cursor = id;
      if (kind === 'telemetry') {
        setLatest(payload);
        setPoints((old) =>
          appendPoint(old, [
            payload.sim_time_s,
            payload.measured_net_g,
            payload.state,
            payload.pump_on,
            payload.fill_id,
          ]),
        );
      } else if (kind === 'status') {
        if (job) {
          safeRefresh();
        } else {
          setStation((old) => {
            if (old?.last_seen_at && payload.online && Date.parse(old.last_seen_at) > Date.parse(payload.received_at))
              return old;
            return {
              ...old,
              payload,
              online: payload.online,
              state: payload.state,
              last_seen_at: payload.online ? payload.received_at : old?.last_seen_at,
            };
          });
          setIssue('');
        }
      } else {
        safeRefresh(kind === 'result');
      }
    }
    async function startPolling() {
      if (pollingStarted) return;
      pollingStarted = true;
      stream?.close();
      if (alive) setFeed('Polling');
      async function poll() {
        if (!alive) return;
        try {
          const events = await api('/events/poll?after_id=' + cursor);
          events.forEach(consume);
          if (alive) setIssue('');
        } catch (error) {
          if (alive) setIssue(error.message);
        }
        if (alive) polling = setTimeout(poll, 500);
      }
      poll();
      safeRefresh(true);
    }
    async function start() {
      try {
        const snapshot = await refresh.current();
        cursor = snapshot.event_id || 0;
        // Restore the current curve on a deep link, including paused batches.
        if (snapshot.active_job_id) {
          const rows = await api('/station/trace');
          const fill = rows.at(-1)?.fill_id;
          if (alive)
            setPoints(
              rows
                .filter((row) => row.fill_id === fill)
                .map((row) => [row.sim_time_s, JSON.parse(row.mass), null, null, fill]),
            );
        }
        await refreshFills.current();
      } catch (error) {
        if (alive) setIssue(error.message);
      }
      if (!alive) return;
      if (cloud || !window.EventSource || new URLSearchParams(window.location.search).get('transport') === 'poll') {
        startPolling();
        return;
      }
      stream = new EventSource('/api/events?after_id=' + cursor);
      stream.onopen = () => {
        clearTimeout(delayed);
        if (alive) setFeed('Live stream');
      };
      stream.onerror = () => {
        if (alive) {
          clearTimeout(delayed);
          delayed = setTimeout(startPolling, 1400);
        }
      };
      delayed = setTimeout(startPolling, 2500);
      for (const name of kinds) {
        stream.addEventListener(name, (event) => consume(JSON.parse(event.data)));
      }
    }
    start();
    return () => {
      alive = false;
      clearTimeout(polling);
      clearTimeout(delayed);
      stream?.close();
    };
  }, []);

  const current = station?.active_job_id;
  const reading = !current || latest?.job_id === current ? latest : null;
  return {
    station,
    latest: reading,
    points: reading ? points : [],
    recent,
    feed,
    issue,
    connection: connectivity(station),
    refresh: () => refresh.current(),
  };
}
