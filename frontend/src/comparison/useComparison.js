import {useEffect, useState} from 'react';
import {api} from '../api.js';
import {appendFrames} from './data.js';

export const ACTIVE = ['queued', 'running', 'paused'];
export function useComparison(requested) {
  const [browser, setBrowser] = useState({items: [], worker: null});
  const [run, setRun] = useState(null);
  const [frames, setFrames] = useState([]);
  const [network, setNetwork] = useState(null);
  const [clock, setClock] = useState(Date.now());
  const id = requested || browser.worker?.active_id;

  useEffect(() => {
    let alive = true;
    let deadline;
    async function list() {
      try {
        const value = await api('/comparisons');
        if (alive) {
          setBrowser(value);
          if (!id) setNetwork(null);
        }
      } catch (err) {
        if (alive && !id) setNetwork(err);
      } finally {
        if (alive) deadline = setTimeout(list, id ? 2300 : 900);
      }
    }
    list();
    return () => {
      alive = false;
      clearTimeout(deadline);
    };
  }, [id]);

  useEffect(() => {
    let alive = true;
    let deadline;
    setRun(null);
    setFrames([]);
    if (!id) return undefined;
    async function update() {
      let interval = 250;
      try {
        const value = await api('/comparisons/' + id);
        interval = ACTIVE.includes(value.status) ? 180 : 1500;
        if (alive) {
          setRun(value);
          setFrames((old) => appendFrames(old, value.snapshot?.frames));
          setBrowser((old) => ({
            ...old,
            worker: value.worker,
            items: old.items.map((item) =>
              item.id === value.id && item.status !== value.status ? {...item, status: value.status} : item,
            ),
          }));
          setNetwork(null);
        }
      } catch (err) {
        if (alive) setNetwork(err);
      } finally {
        if (alive) deadline = setTimeout(update, interval);
      }
    }
    update();
    return () => {
      alive = false;
      clearTimeout(deadline);
    };
  }, [id]);
  useEffect(() => {
    const interval = setInterval(() => setClock(Date.now()), 240);
    return () => clearInterval(interval);
  }, []);
  const worker = run?.worker || browser.worker;
  const fresh = worker?.online && clock - Date.parse(worker.seen_at) < 3000;
  return {browser, run, frames, network, online: !network && !!fresh, id};
}
