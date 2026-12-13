import {useState} from 'react';
import {api, label} from './api.js';

export function usePacing(live) {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  const station = live.station;
  const paused = !!station?.payload?.paused;
  const enabled = !pending && live.connection === 'Connected' && station?.job_status === 'running';
  async function send(action, speed) {
    if (!enabled) return;
    setPending(true);
    setError('');
    try {
      const {token} = await api('/bootstrap');
      const {command_id} = await api('/jobs/' + station.active_job_id + '/commands', {action, speed}, token);
      const deadline = Date.now() + 13000;
      while (Date.now() < deadline) {
        const ack = await api('/commands/' + command_id);
        if (ack.status === 'completed') {
          await live.refresh();
          return;
        }
        if (['expired', 'rejected'].includes(ack.status)) throw new Error(ack.error_code || label(ack.status));
        await new Promise((resolve) => setTimeout(resolve, 180));
      }
      throw new Error('Worker confirmation unavailable');
    } catch (err) {
      setError(err.message);
    } finally {
      setPending(false);
    }
  }
  return {
    paused,
    enabled,
    pending,
    error,
    toggle: () => send(paused ? 'resume' : 'pause'),
    speed: station?.payload?.speed || 1,
    setSpeed: (value) => send('speed', value),
  };
}
