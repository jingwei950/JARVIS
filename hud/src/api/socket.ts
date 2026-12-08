import { useHud } from '../store';
import type { Command, ServerEvent } from './types';

let ws: WebSocket | null = null;
let retry = 0;
let timer: number | undefined;

function url(): string {
  const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
  return `${proto}//${location.host}/ws`;
}

export function connect(): void {
  clearTimeout(timer);
  ws = new WebSocket(url());
  ws.onopen = () => {
    retry = 0;
    useHud.setState({ connected: true });
  };
  ws.onmessage = (m) => {
    try {
      useHud.getState().apply(JSON.parse(m.data) as ServerEvent);
    } catch (err) {
      console.warn('bad event', err);
    }
  };
  ws.onclose = () => {
    useHud.setState({ connected: false });
    // Back off from 0.5 s to 5 s; Python may be restarting.
    const wait = Math.min(5000, 500 * 2 ** retry++);
    timer = window.setTimeout(connect, wait);
  };
  ws.onerror = () => ws?.close();
}

export function send(cmd: Command): void {
  if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify(cmd));
}
