import { useEffect, useState } from 'react';
import type { CSSProperties, PointerEvent } from 'react';
import type { HomeMeter, ReportCard } from '../api/types';
import { send } from '../api/socket';

// Smart home widgets (Chu Lai devices), drawn as in the "JARVIS smart home widget cards" design:
// a big number or one-word title, a row of LABEL VALUE facts, a meter, and the device's controls.
// Device facts only, never JARVIS's voice. The accent marks only a power chip that is on.

const caption: CSSProperties = { fontSize: 11, lineHeight: '14px', letterSpacing: '0.08em', color: 'var(--ink-label)' };
const body: CSSProperties = { fontSize: 12, lineHeight: '19px', color: 'var(--ink-body)' };
const stat: CSSProperties = { fontFamily: 'var(--font-display)', fontWeight: 700, fontSize: 72, lineHeight: '72px', fontVariantNumeric: 'tabular-nums' };
const title: CSSProperties = { fontFamily: 'var(--font-display)', fontWeight: 700, fontSize: 30, lineHeight: '32px', letterSpacing: '0.02em', textTransform: 'uppercase' };
const chip: CSSProperties = { height: 34, padding: '0 12px', border: '1px solid var(--line-control)', borderRadius: 0, background: 'var(--plate-chip)', color: 'var(--ink)', font: 'inherit', fontSize: 11, fontWeight: 600, letterSpacing: '0.1em', cursor: 'pointer' };
const hatch = 'repeating-linear-gradient(135deg, rgba(143,208,255,0.34) 0px, rgba(143,208,255,0.34) 6px, rgba(143,208,255,0.08) 6px, rgba(143,208,255,0.08) 12px)';

// A tap on a control must not start a card drag.
const keep = (e: PointerEvent) => e.stopPropagation();

function Rows({ rows, tag }: { rows?: string[][]; tag?: string }) {
  if (!rows?.length && !tag) return null;
  return (
    <div style={{ display: 'flex', gap: 16, fontSize: 11, lineHeight: '16px', letterSpacing: '0.08em', color: 'var(--ink-label)', whiteSpace: 'nowrap' }}>
      {(rows || []).map(([k, v]) => <span key={k}>{k} <b style={{ fontWeight: 600, color: 'var(--ink)' }}>{v}</b></span>)}
      {tag && <span style={{ marginLeft: 'auto', color: 'var(--ink-muted)' }}>{tag}</span>}
    </div>
  );
}

function Meter({ m }: { m: HomeMeter }) {
  const pct = (v: number) => Math.max(0, Math.min(100, ((v - m.min) / Math.max(1e-6, m.max - m.min)) * 100));
  if (m.type === 'blocks') {
    const n = Math.round(m.max - m.min), on = Math.round(m.value - m.min);
    return (
      <div aria-hidden="true" style={{ display: 'flex', gap: 4, height: 12 }}>
        {Array.from({ length: n }, (_, i) => <div key={i} style={{ flex: 1, background: i < on ? 'var(--ink)' : 'var(--track)' }} />)}
      </div>
    );
  }
  if (m.type === 'dashes') {
    return (
      <div aria-hidden="true" style={{ height: 10, background: 'repeating-linear-gradient(90deg, var(--track) 0px, var(--track) 6px, transparent 6px, transparent 9px)' }}>
        <div className="bx" style={{ width: `${pct(m.value)}%`, height: 10, background: 'repeating-linear-gradient(90deg, var(--ink) 0px, var(--ink) 6px, transparent 6px, transparent 9px)' }} />
      </div>
    );
  }
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 6, marginTop: 2 }}>
      <div aria-hidden="true" style={{ position: 'relative', height: 10, background: 'var(--track)' }}>
        {m.mark != null && <div style={{ position: 'absolute', top: 0, left: `${pct(m.mark)}%`, width: 1, height: 10, background: 'var(--ink-label)' }} />}
        <div style={{ position: 'absolute', top: -4, left: `${pct(m.value)}%`, width: 2, height: 18, marginLeft: -1, background: 'var(--ink)', transition: 'left .3s ease-out' }} />
      </div>
      {m.ticks && <div style={{ ...caption, display: 'flex', justifyContent: 'space-between' }}>{m.ticks.map((t) => <span key={t}>{t}</span>)}</div>}
    </div>
  );
}

export function HomeBody({ card }: { card: ReportCard }) {
  // A control shows SETTING until the device's new state arrives as a fresh card.
  const [busy, setBusy] = useState(false);
  const [target, setTarget] = useState<number | undefined>(card.target);
  useEffect(() => { setBusy(false); setTarget(card.target); }, [card]);
  useEffect(() => {
    if (!busy) return;
    const t = window.setTimeout(() => setBusy(false), 8000);
    return () => window.clearTimeout(t);
  }, [busy]);

  const where = { room: card.room, kind: card.device, device: card.name };
  const change = (patch: { power?: boolean; target?: number }) => { setBusy(true); send({ type: 'home.change', ...where, ...patch }); };
  const on = card.power === true;
  const power = card.power != null && card.device !== 'summary' && (
    <button type="button" aria-pressed={on} aria-label={`${card.name || card.device} power`} onPointerDown={keep}
      onClick={() => change({ power: !on })} style={{ ...chip, minWidth: 64, borderColor: on ? 'var(--accent)' : 'var(--line-control)' }}>
      {on ? 'ON' : 'OFF'}
    </button>
  );
  const step = (d: number) => {
    const t = Math.max(18, Math.min(32, (target ?? 24) + d));
    setTarget(t);
    change({ target: t });
  };
  const spinner = busy && (
    <span aria-label="Setting" style={{ ...caption, display: 'inline-flex', alignItems: 'center', gap: 6 }}>
      <span aria-hidden="true" style={{ animation: 'spin .7s linear infinite', width: 12, height: 12, boxSizing: 'border-box', border: '2px solid rgba(234,244,255,0.25)', borderTopColor: 'var(--ink)', borderRadius: '50%' }} />SETTING
    </span>
  );

  if (card.state === 'problem') {
    return (
      <>
        <span style={title}>{card.title || 'NO REPLY'}</span>
        <div aria-hidden="true" style={{ flex: 'none', height: 8, background: hatch }} />
        {card.note && <span style={body}>{card.note}</span>}
      </>
    );
  }
  if (!card.big) {
    // Off, or a device with a one-word state (the purifier's mode).
    return (
      <>
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
          <span style={title}>{card.title}</span>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>{spinner}{power}</div>
        </div>
        {card.steps && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
            <div aria-hidden="true" style={{ display: 'flex', gap: 4 }}>
              {card.steps.options.map((o) => <div key={o} style={{ flex: 1, height: 10, background: o === card.steps!.value ? 'var(--ink)' : 'var(--track)' }} />)}
            </div>
            <div style={{ ...caption, display: 'flex' }}>
              {card.steps.options.map((o) => <span key={o} style={{ flex: 1, color: o === card.steps!.value ? 'var(--ink)' : undefined }}>{o}</span>)}
            </div>
          </div>
        )}
        <Rows rows={card.rows} tag={card.tag} />
        {card.note && <span style={body}>{card.note}</span>}
      </>
    );
  }
  const big = card.device === 'aircon' && target != null ? `${Math.round(target)}°` : card.big;
  const meter = card.meter && card.device === 'aircon' && target != null ? { ...card.meter, value: target } : card.meter;
  return (
    <>
      <div style={{ display: 'flex', alignItems: 'flex-end', justifyContent: 'space-between', gap: 8 }}>
        <div style={{ display: 'flex', alignItems: 'flex-end', gap: 10, minWidth: 0 }}>
          <span style={stat}>{big}</span>
          {card.caption && (
            <span style={{ ...caption, paddingBottom: 8, display: 'flex', flexDirection: 'column' }}>
              {card.caption.map((c, i) => <span key={i}>{c || ' '}</span>)}
            </span>
          )}
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, paddingBottom: 4 }}>
          {spinner}
          {card.device === 'aircon' && on && target != null && (
            <>
              <button type="button" aria-label="Lower the set point" onPointerDown={keep} onClick={() => step(-1)} style={{ ...chip, width: 34, padding: 0, fontSize: 14 }}>−</button>
              <button type="button" aria-label="Raise the set point" onPointerDown={keep} onClick={() => step(1)} style={{ ...chip, width: 34, padding: 0, fontSize: 14 }}>+</button>
            </>
          )}
          {power}
        </div>
      </div>
      {card.device === 'light' && meter && <Meter m={meter} />}
      {card.device === 'fan' && meter && <Meter m={meter} />}
      <Rows rows={card.rows} tag={card.tag} />
      {card.device !== 'light' && card.device !== 'fan' && meter && <Meter m={meter} />}
      {card.meter2 && <Meter m={card.meter2} />}
      {card.note && <span style={body}>{card.note}</span>}
    </>
  );
}
