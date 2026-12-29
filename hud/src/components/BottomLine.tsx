import { useEffect, useRef } from 'react';
import { send } from '../api/socket';
import { chip } from './ChipRow';
import { live, useHud } from '../store';
import type { JarvisState } from '../api/types';

const CAPS: Record<JarvisState, string> = {
  initialising: 'STARTING', standby: 'STANDBY', listening: 'LISTENING', thinking: 'THINKING', speaking: 'SPEAKING',
  working: 'WORKING', report: 'REPORT', camera: 'CAMERA', muted: 'MUTED', sleeping: 'SLEEPING', error: 'ERROR',
};

const BARS = Array.from({ length: 30 }, (_, i) => 0.55 + 0.45 * Math.sin((i / 29) * Math.PI));

/** Voice meter: thin bars that ripple like a waveform while listening and rest as a slow swell. */
function VoiceMeter({ listening }: { listening: boolean }) {
  const ref = useRef<HTMLDivElement>(null);
  const db = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    let raf = 0;
    const t0 = performance.now();
    let env = 0;
    const reduced = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
    const frame = (now: number) => {
      raf = requestAnimationFrame(frame);
      const t = reduced ? 0 : (now - t0) / 1000;
      const raw = live.mic;
      env += (raw - env) * (raw > env ? 0.5 : 0.12);
      const bars = ref.current?.children;
      if (bars) {
        const nb = bars.length;
        for (let i = 0; i < nb; i++) {
          const u = nb > 1 ? i / (nb - 1) : 0.5, bell = 0.35 + 0.65 * Math.sin(u * Math.PI);
          const wave = 0.5 + 0.5 * Math.sin(t * 11 + i * 0.9) * Math.sin(t * 6.3 - i * 0.37);
          const v = listening ? 0.12 + env * bell * (0.3 + 0.7 * wave) * 0.88 : 0.1 + 0.05 * (0.5 + 0.5 * Math.sin(t * 1.6 + i * 0.45));
          (bars[i] as HTMLElement).style.transform = `scaleY(${Math.min(1, v).toFixed(3)})`;
        }
      }
      if (db.current) db.current.textContent = `${Math.round(live.db)} dB`;
    };
    raf = requestAnimationFrame(frame);
    return () => cancelAnimationFrame(raf);
  }, [listening]);

  return (
    <>
      <div ref={ref} aria-hidden="true" style={{ flex: 'none', width: 150, height: 28, display: 'flex', alignItems: 'center', gap: 2 }}>
        {BARS.map((o, i) => (
          <div key={i} style={{ flex: 'none', width: 3, height: 28, borderRadius: 2, background: listening ? 'var(--accent)' : 'var(--ink-white)', opacity: o, transform: 'scaleY(0.1)' }} />
        ))}
      </div>
      <span ref={db} style={{ flex: 'none', width: 56, fontSize: 11, letterSpacing: '0.06em', color: 'var(--ink-label)', fontVariantNumeric: 'tabular-nums' }}>-48 dB</span>
    </>
  );
}

export function BottomLine() {
  const state = useHud((s) => s.state);
  const heard = useHud((s) => s.heard);
  const sys = useHud((s) => s.system);
  const loading = useHud((s) => s.engines?.loading);
  const noSound = useHud((s) => s.noSound);
  const wakeWord = useHud((s) => s.wakeWord);
  const remembered = useHud((s) => s.remembered);
  const listening = state === 'listening';
  const idle = state === 'standby' || state === 'initialising';
  const text = (loading || noSound || remembered) && idle ? '' : heard || (idle ? 'Say “Jarvis” to start' : state === 'sleeping' ? (wakeWord ? 'Asleep. Say “Hey Jarvis” or press WAKE' : 'Asleep. Press WAKE, or type in HISTORY') : '');
  const color = heard ? (listening ? 'var(--ink)' : 'var(--ink-label)') : 'var(--ink-muted)';

  return (
    <div style={{ position: 'absolute', left: 48, right: 48, bottom: 22, zIndex: 6, height: 40, display: 'flex', alignItems: 'center', gap: 14 }}>
      <VoiceMeter listening={listening} />
      <span role="status" style={{ flex: 'none', padding: '4px 8px', border: '1px solid var(--line-control)', fontSize: 11, lineHeight: '14px', fontWeight: 600, letterSpacing: '0.1em', color: state === 'muted' ? 'var(--accent)' : undefined }}>
        {CAPS[state] || 'STANDBY'}
      </span>
      {state === 'sleeping' && <button type="button" onClick={() => send({ type: 'wake' })} style={{ ...chip(true), flex: 'none' }}>WAKE</button>}
      <div style={{ flex: 1, minWidth: 0, display: 'flex', alignItems: 'center', gap: 6, fontSize: 14, lineHeight: '20px', whiteSpace: 'nowrap', overflow: 'hidden' }}>
        <span style={{ color, overflow: 'hidden', textOverflow: 'ellipsis' }}>{text}</span>
        {listening && <span className="bl" aria-hidden="true" style={{ flex: 'none', width: 8, height: 16, background: 'var(--accent)' }} />}
        {noSound && <span role="alert" style={{ color: 'var(--accent)', overflow: 'hidden', textOverflow: 'ellipsis' }}>{noSound}</span>}
        {remembered && !noSound && <span role="status" style={{ color: 'var(--ink-label)', overflow: 'hidden', textOverflow: 'ellipsis' }}>{remembered}</span>}
        {loading && !noSound && !remembered && (
          <span style={{ flex: text ? 'none' : undefined, maxWidth: '100%', overflow: 'hidden', textOverflow: 'ellipsis', fontVariantNumeric: 'tabular-nums' }}>
            Loading {loading.name}<span style={{ color: 'var(--ink-label)' }}>{loading.pct != null && ` · ${loading.pct}%`} · {loading.stage}</span>
          </span>
        )}
      </div>
      <div style={{ flex: 'none', display: 'flex', gap: 16, fontSize: 11, letterSpacing: '0.08em', color: 'var(--ink-label)', fontVariantNumeric: 'tabular-nums' }}>
        <span>CPU {Math.round(sys.cpu)}%</span>
        <span>MEM {Math.round(sys.mem)}%</span>
        <span>NET {sys.net.toFixed(1)} MB/S</span>
      </div>
    </div>
  );
}
