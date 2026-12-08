import { forwardRef, useCallback, useEffect, useImperativeHandle, useLayoutEffect, useRef, useState } from 'react';
import type { CSSProperties, KeyboardEvent, PointerEvent } from 'react';
import type { ReportCard } from '../api/types';
import { send } from '../api/socket';
import { useHud } from '../store';
import { play } from '../lib/sound';
import { HomeBody } from './HomeCard';

// Card motion from the design system: preview blink, glide in from the card's own side,
// top-down content fade, border drawn from the top left, halo and one pulse.
export interface Motion { speed: number; gap: number; travel: number; from: 'edges' | 'centre'; preview: boolean; reveal: boolean }
export const MOTION: Motion = { speed: 550, gap: 90, travel: 160, from: 'edges', preview: true, reveal: true };

const SIZE: Record<ReportCard['kind'], [number, number]> = {
  bars: [408, 220], stat: [220, 172], headline: [300, 168], image: [280, 188], hbars: [352, 196], line: [408, 192], text: [300, 168],
  news: [300, 150], weather: [344, 222], video: [252, 452], home: [300, 180],
};
// Text widgets grow to fit what they say: wider when few are showing, taller when the text is long.
const FIT = new Set<ReportCard['kind']>(['news', 'text', 'headline']);
const textLen = (c: ReportCard) => (c.title || '').length * 1.6 + (c.body || '').length;
function fitSize(card: ReportCard, count: number): [number, number] {
  const len = textLen(card);
  const base = count <= 2 ? 520 : count <= 4 ? 420 : count <= 6 ? 340 : 300;
  const w = Math.min(base + (len > 500 ? 80 : 0), 600);
  const perLine = (w - 32) / 7.4; // IBM Plex Mono at 12px
  const lines = Math.ceil(((card.body || '').length || 1) / perLine) + Math.ceil(((card.title || '').length * (card.kind === 'news' ? 1.25 : 2.2)) / perLine);
  return [w, Math.min(560, 28 + 16 + 8 + lines * 20 + 16)];
}
// With no input, widgets close after this long and the reticle goes back to rest.
export const AUTO_CLOSE_MS = 120_000;

// Keep clear of the docked reticle (bottom right) and of each other.
const RETICLE: [number, number, number, number] = [1120, 590, 320, 310];
const hits = (a: number[], b: number[], gap = 16) => a[0] < b[0] + b[2] + gap && b[0] < a[0] + a[2] + gap && a[1] < b[1] + b[3] + gap && b[1] < a[1] + a[3] + gap;
function freeSpot(w: number, h: number, x: number, y: number, taken: number[][]): { x: number; y: number } {
  const ok = (cx: number, cy: number) => !hits([cx, cy, w, h], RETICLE, 0) && taken.every((t) => !hits([cx, cy, w, h], t));
  const start = clampXY(w, h, x, y);
  if (ok(start.x, start.y)) return start;
  let best: { x: number; y: number } | null = null, bd = Infinity;
  for (let cy = 96; cy <= 826 - h; cy += 16) {
    for (let cx = 24; cx <= 1440 - w - 24; cx += 16) {
      const d = Math.hypot(cx - start.x, (cy - start.y) * 1.4);
      if (d < bd && ok(cx, cy)) { bd = d; best = { x: cx, y: cy }; }
    }
  }
  return best || start;
}
function clampXY(w: number, h: number, x: number, y: number) {
  return { x: Math.round(Math.max(8, Math.min(1440 - w - 8, x))), y: Math.round(Math.max(84, Math.min(826 - h, y))) };
}

const reduced = () => !!window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
const MASK = 'linear-gradient(to bottom, #000 0%, #000 33.3%, transparent 66.6%, transparent 100%)';
const clamp = (w: number, h: number, x: number, y: number) => ({
  x: Math.round(Math.max(8, Math.min(1440 - w - 8, x))), y: Math.round(Math.max(84, Math.min(826 - h, y))),
});

function vec(cx: number, cy: number, from: Motion['from']): [number, number] {
  let vx = (cx - 720) / 720, vy = (cy - 450) / 450;
  const len = Math.hypot(vx, vy);
  if (len < 0.08) { vx = 0; vy = 1; } else { vx /= len; vy /= len; }
  return from === 'centre' ? [-vx, -vy] : [vx, vy];
}

function maskFrames() {
  return {
    maskImage: [MASK, MASK], maskSize: ['100% 300%', '100% 300%'], maskRepeat: ['no-repeat', 'no-repeat'], maskPosition: ['0% 100%', '0% 0%'],
    webkitMaskImage: [MASK, MASK], webkitMaskSize: ['100% 300%', '100% 300%'], webkitMaskRepeat: ['no-repeat', 'no-repeat'], webkitMaskPosition: ['0% 100%', '0% 0%'],
  } as unknown as Keyframe[] & PropertyIndexedKeyframes;
}

function enter(el: HTMLElement, cx: number, cy: number, m: Motion) {
  if (reduced() || !el.animate) return;
  const v = vec(cx, cy, m.from), speed = m.speed;
  el.animate({ transform: [`translate(${(v[0] * m.travel).toFixed(1)}px, ${(v[1] * m.travel).toFixed(1)}px) scale(0.96)`, 'translate(0px, 0px) scale(1)'] }, { duration: speed, easing: 'cubic-bezier(0.22, 0.61, 0.36, 1)' });
  el.animate({ opacity: [0, 1] }, { duration: speed * 0.65, easing: 'ease-out' });
  const ink = el.querySelector<HTMLElement>('[data-ink]'), glow = el.querySelector<HTMLElement>('[data-glow]');
  const edge = el.querySelector<SVGPathElement>('[data-edge]'), halo = el.querySelector<HTMLElement>('[data-halo]');
  let done = speed;
  if (m.reveal) {
    const wipe: KeyframeAnimationOptions = { duration: speed * 0.9, delay: speed * 0.8, easing: 'cubic-bezier(0.3, 0.4, 0.4, 1)', fill: 'backwards' };
    if (ink) { ink.animate({ opacity: [0, 1, 1], offset: [0, 0.5, 1] }, wipe); ink.animate(maskFrames(), wipe); }
    done = speed * 1.7;
  } else if (ink) ink.animate({ opacity: [0, 0, 1], offset: [0, 0.3, 1] }, { duration: speed * 0.8, easing: 'ease-out' });
  let drawn = done;
  if (edge?.getTotalLength) {
    const len = Math.ceil(edge.getTotalLength()) + 2;
    edge.animate({ strokeDasharray: [`${len} ${len}`, `${len} ${len}`], strokeDashoffset: [len, 0] }, { duration: speed * 0.9, delay: done, easing: 'cubic-bezier(0.4, 0, 0.3, 1)', fill: 'backwards' });
    drawn = done + speed * 0.9;
  }
  halo?.animate({ opacity: [0, 1] }, { duration: speed * 0.5, delay: drawn - speed * 0.2, easing: 'ease-out', fill: 'backwards' });
  glow?.animate({ opacity: [0, 1, 0], offset: [0, 0.3, 1] }, { duration: speed, delay: drawn - speed * 0.1, easing: 'ease-out' });
}

// --- card bodies -------------------------------------------------------------------------

const label: CSSProperties = { flex: 'none', paddingRight: 32, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis', fontSize: 11, lineHeight: '16px', fontWeight: 600, letterSpacing: '0.1em', color: 'var(--ink-label)' };
const body: CSSProperties = { fontSize: 12, lineHeight: '19px', color: 'var(--ink-body)' };
const display = (size: number): CSSProperties => ({ fontFamily: 'var(--font-display)', fontWeight: 700, fontSize: size, lineHeight: `${size === 72 ? 72 : 32}px`, letterSpacing: size === 72 ? undefined : '0.02em', textTransform: 'uppercase' });

function Body({ card }: { card: ReportCard }) {
  const items = card.items || [];
  switch (card.kind) {
    case 'bars': {
      const max = card.max || Math.max(1, ...items.map((i) => i.value));
      return (
        <div style={{ flex: 1, minHeight: 0, display: 'flex', alignItems: 'flex-end', gap: 12, padding: '0 4px' }}>
          {items.map((b) => (
            <div key={b.label} style={{ flex: 1, display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 6 }}>
              <span style={{ fontSize: 11, lineHeight: '14px', color: 'var(--ink)', fontVariantNumeric: 'tabular-nums' }}>{b.value.toFixed(1)}</span>
              <div className="by" style={{ width: 30, height: Math.round((b.value / max) * 112), background: b.label === card.peak ? 'var(--accent)' : 'var(--ink)' }} />
              <span style={{ fontSize: 11, lineHeight: '14px', letterSpacing: '0.08em', color: 'var(--ink-label)' }}>{b.label}</span>
            </div>
          ))}
        </div>
      );
    }
    case 'hbars': {
      const max = card.max || Math.max(1, ...items.map((i) => i.value));
      return (
        <div style={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column', justifyContent: 'space-between' }}>
          {items.map((v) => (
            <div key={v.label} style={{ display: 'flex', alignItems: 'center', gap: 12, fontSize: 11, lineHeight: '16px' }}>
              <span style={{ flex: '0 0 88px', letterSpacing: '0.08em', color: 'var(--ink-label)' }}>{v.label}</span>
              <div style={{ flex: 1, height: 12, background: 'var(--track)' }}>
                <div className="bx" style={{ width: `${Math.round((v.value / max) * 100)}%`, height: 12, background: v.label === card.peak ? 'var(--accent)' : 'var(--ink)' }} />
              </div>
              <span style={{ flex: '0 0 36px', textAlign: 'right', fontVariantNumeric: 'tabular-nums' }}>{v.value.toFixed(1)}</span>
            </div>
          ))}
        </div>
      );
    }
    case 'stat':
      return (<><span style={display(72)}>{card.value}</span>{card.body && <span style={body}>{card.body}</span>}</>);
    case 'headline':
    case 'text':
      return (<>{card.title && <span style={display(30)}>{card.title}</span>}{card.body && <span style={body}>{card.body}</span>}</>);
    case 'news':
      return (
        <>
          {card.title && <span style={{ fontSize: 15, lineHeight: '21px', fontWeight: 600, color: 'var(--ink)' }}>{card.title}</span>}
          {card.body && <span style={body}>{card.body}</span>}
        </>
      );
    case 'weather':
      return (
        <>
          <div style={{ display: 'flex', alignItems: 'flex-end', gap: 14 }}>
            <span style={display(72)}>{card.value}</span>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 2, paddingBottom: 6, minWidth: 0 }}>
              {card.title && <span style={{ ...display(30), whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{card.title}</span>}
              {card.body && <span style={{ ...body, fontSize: 11, lineHeight: '16px' }}>{card.body}</span>}
            </div>
          </div>
          {(card.lines || []).map((l) => <span key={l} style={{ ...body, fontSize: 11, letterSpacing: '0.06em', color: 'var(--ink)' }}>{l}</span>)}
          {!!card.days?.length && (
            <div style={{ display: 'flex', gap: 8, marginTop: 'auto' }}>
              {card.days.map((d) => (
                <div key={d.label} title={d.sky} style={{ flex: 1, display: 'flex', flexDirection: 'column', gap: 2, padding: '6px 8px', background: 'rgba(143,208,255,0.06)' }}>
                  <span style={{ fontSize: 11, lineHeight: '14px', letterSpacing: '0.1em', color: 'var(--ink-label)' }}>{d.label}</span>
                  <span style={{ fontSize: 12, lineHeight: '16px', fontVariantNumeric: 'tabular-nums', color: 'var(--ink)' }}>{d.lo}°–{d.hi}°</span>
                </div>
              ))}
            </div>
          )}
        </>
      );
    case 'home':
      return <HomeBody card={card} />;
    case 'video':
      return (
        <>
          <div style={{ position: 'relative', flex: 1, minHeight: 0, background: 'rgba(143,208,255,0.05)', overflow: 'hidden' }}>
            {card.src && card.file && <AutoVideo src={card.src} style={{ position: 'absolute', inset: 0, width: '100%', height: '100%', objectFit: 'contain', background: '#000' }} />}
            {card.src && !card.file && <iframe src={card.src} title={card.title || card.label} allow="autoplay; encrypted-media; fullscreen; picture-in-picture" allowFullScreen style={{ position: 'absolute', inset: 0, width: '100%', height: '100%', border: 0 }} />}
          </div>
          {card.title && <span style={{ ...body, flex: 'none', display: '-webkit-box', WebkitLineClamp: 2, WebkitBoxOrient: 'vertical', overflow: 'hidden' }}>{card.title}</span>}
        </>
      );
    case 'line': {
      const pts = card.points || [], max = card.max || Math.max(1e-6, ...pts);
      const poly = pts.map((v, i) => `${(16 + (i / Math.max(1, pts.length - 1)) * 600).toFixed(1)},${(140 - (v / max) * 124).toFixed(1)}`).join(' ');
      return (
        <>
          <svg viewBox="0 0 632 150" role="img" aria-label={card.label} style={{ flex: 1, width: '100%', minHeight: 0 }}>
            <path d="M16 22H616M16 64H616M16 106H616" style={{ fill: 'none', stroke: 'var(--line-faint)', strokeWidth: 1.5 }} />
            <polyline className="dr" points={poly} style={{ fill: 'none', stroke: 'var(--ink)', strokeWidth: 3, strokeLinejoin: 'round', strokeLinecap: 'round' }} />
          </svg>
          {card.ticks && (
            <div style={{ flex: 'none', display: 'flex', justifyContent: 'space-between', padding: '0 10px', fontSize: 11, lineHeight: '14px', letterSpacing: '0.08em', color: 'var(--ink-label)' }}>
              {card.ticks.map((t) => <span key={t}>{t}</span>)}
            </div>
          )}
        </>
      );
    }
    case 'image':
      return (
        <div style={{ position: 'relative', flex: 1, minHeight: 0, background: 'rgba(143,208,255,0.05)', overflow: 'hidden' }}>
          {card.src ? (
            <img src={card.src} alt={card.body || card.label} className="late" referrerPolicy="no-referrer" onError={(e) => { e.currentTarget.style.display = 'none'; }} style={{ position: 'absolute', inset: 0, width: '100%', height: '100%', objectFit: 'cover' }} />
          ) : (
            <div className="late" style={{ position: 'absolute', inset: 0, display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', gap: 8, background: 'repeating-linear-gradient(135deg, rgba(143,208,255,0.09) 0px, rgba(143,208,255,0.09) 10px, transparent 10px, transparent 20px)' }}>
              <svg aria-hidden="true" viewBox="0 0 24 24" style={{ width: 28, height: 28, fill: 'none', stroke: 'var(--ink-label)', strokeWidth: 1.4, strokeLinecap: 'round', strokeLinejoin: 'round' }}><rect x="3" y="5" width="18" height="14" rx="1" /><path d="M3 16l5-5 4 4 3-3 6 6" /><circle cx="15.5" cy="9.5" r="1.5" /></svg>
              <span style={{ ...body, textAlign: 'center' }}>{card.body || 'Picture'}</span>
            </div>
          )}
          <div className="fl" aria-hidden="true" style={{ position: 'absolute', inset: 0, background: 'var(--ink)', pointerEvents: 'none' }} />
          <div className="sp" aria-hidden="true" style={{ position: 'absolute', left: '50%', top: '50%', width: 18, height: 18, boxSizing: 'border-box', margin: '-9px 0 0 -9px', border: '2px solid rgba(234,244,255,0.25)', borderTopColor: 'var(--ink)', borderRadius: '50%' }} />
        </div>
      );
    default:
      return null;
  }
}

// Plays as soon as it lands; where the window won't start sound on its own, it starts muted
// (the controls unmute it).
function AutoVideo({ src, style }: { src: string; style: CSSProperties }) {
  const v = useRef<HTMLVideoElement>(null);
  useEffect(() => {
    const el = v.current;
    if (!el) return;
    el.play().catch(() => { el.muted = true; el.play().catch(() => undefined); });
  }, [src]);
  return <video ref={v} src={src} autoPlay controls loop playsInline preload="auto" style={style} />;
}

function Grip() {
  return (
    <svg aria-hidden="true" viewBox="0 0 12 12" style={{ width: 12, height: 12, fill: 'currentColor' }}>
      {[2, 6, 10].flatMap((y) => [3, 9].map((x) => <circle key={`${x}-${y}`} cx={x} cy={y} r="1.1" />))}
    </svg>
  );
}

interface Placed { card: ReportCard; key: string; w: number; h: number; x: number; y: number; z: number }

interface CardProps { p: Placed; motion: Motion; onMove: (key: string, x: number, y: number, done: boolean) => void; onFront: (key: string) => void; onSize: (key: string, h: number) => void }

function Card({ p, motion, onMove, onFront, onSize }: CardProps) {
  const el = useRef<HTMLDivElement>(null);
  const drag = useRef<{ px: number; py: number; x: number; y: number; nx: number; ny: number; k: number; on: boolean } | null>(null);

  const fit = FIT.has(p.card.kind) && !p.card.h;
  const [mh, setMh] = useState<number | null>(fit ? null : p.h);
  const entered = useRef(false);
  // Fitted cards are measured first, so the border is drawn around the real size.
  useLayoutEffect(() => {
    if (!fit || !el.current) return;
    const h = el.current.offsetHeight;
    setMh(h);
    onSize(p.key, h); // the layout stacks the next card under the real height, not the estimate
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fit, p.card.title, p.card.body, p.w]);
  useLayoutEffect(() => {
    if (mh === null || entered.current || !el.current) return;
    entered.current = true;
    enter(el.current, p.x + p.w / 2, p.y + mh / 2, motion);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mh]);
  const h = mh ?? p.h;

  const down = (e: PointerEvent<HTMLDivElement>) => {
    if (e.button > 0 || !el.current) return;
    try { el.current.getAnimations({ subtree: true }).forEach((a) => a.finish()); } catch { /* ignore */ }
    const k = el.current.offsetWidth ? el.current.getBoundingClientRect().width / el.current.offsetWidth || 1 : 1;
    drag.current = { px: e.clientX, py: e.clientY, x: p.x, y: p.y, nx: p.x, ny: p.y, k, on: false };
    el.current.setPointerCapture(e.pointerId);
    onFront(p.key);
    send({ type: 'hud.hold' });
  };
  const move = (e: PointerEvent<HTMLDivElement>) => {
    const d = drag.current;
    if (!d || !el.current) return;
    const dx = (e.clientX - d.px) / d.k, dy = (e.clientY - d.py) / d.k;
    if (!d.on && Math.abs(dx) + Math.abs(dy) < 3) return;
    d.on = true;
    const n = clamp(p.w, p.h, d.x + dx, d.y + dy);
    d.nx = n.x; d.ny = n.y;
    el.current.style.transform = `translate(${n.x - d.x}px, ${n.y - d.y}px)`;
  };
  const up = (e: PointerEvent<HTMLDivElement>) => {
    const d = drag.current;
    drag.current = null;
    if (!d || !el.current) return;
    try { el.current.releasePointerCapture(e.pointerId); } catch { /* ignore */ }
    el.current.style.transform = '';
    if (d.on) { onMove(p.key, d.nx, d.ny, true); play('drop'); }
  };
  const key = (e: KeyboardEvent<HTMLButtonElement>) => {
    const m = ({ ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] } as Record<string, number[]>)[e.key];
    if (!m) return;
    e.preventDefault();
    const step = e.shiftKey ? 48 : 16;
    const n = clamp(p.w, p.h, p.x + m[0] * step, p.y + m[1] * step);
    onFront(p.key);
    onMove(p.key, n.x, n.y, true);
    send({ type: 'hud.hold' });
  };

  return (
    <div ref={el} className="card" data-card={p.key} onPointerDown={down} onPointerMove={move} onPointerUp={up} onPointerCancel={up}
      style={{ position: 'absolute', left: p.x, top: p.y, zIndex: p.z, width: p.w, height: fit ? 'auto' : p.h, maxHeight: 640, boxSizing: 'border-box', padding: '14px 16px', border: '1px solid transparent', background: 'var(--plate)', display: 'flex', flexDirection: 'column', pointerEvents: 'auto', touchAction: 'none', userSelect: 'none', cursor: drag.current ? 'grabbing' : 'grab' }}>
      <div data-halo="1" aria-hidden="true" style={{ position: 'absolute', inset: -1, boxShadow: 'var(--halo)', pointerEvents: 'none' }} />
      <svg aria-hidden="true" viewBox={`0 0 ${p.w} ${h}`} style={{ position: 'absolute', left: -1, top: -1, width: p.w, height: h, overflow: 'visible', pointerEvents: 'none' }}>
        <path data-edge="1" d={`M0.5 0.5H${p.w - 0.5}V${h - 0.5}H0.5V0`} style={{ fill: 'none', stroke: 'var(--frame)', strokeWidth: 1 }} />
      </svg>
      <div data-glow="1" aria-hidden="true" style={{ position: 'absolute', inset: -1, border: '1px solid var(--glow-hot)', boxShadow: 'var(--pulse)', opacity: 0, pointerEvents: 'none' }} />
      <div data-ink="1" style={{ flex: fit ? 'none' : 1, minHeight: 0, display: 'flex', flexDirection: 'column', gap: p.card.kind === 'hbars' ? 10 : 8, overflow: 'hidden' }}>
        <div style={label}>{p.card.label}</div>
        <Body card={p.card} />
      </div>
      <button type="button" onKeyDown={key} aria-label={`Move the ${p.card.label.toLowerCase()} card. Drag it, or use the arrow keys.`} className="jv-grip" style={{ cursor: 'inherit' }}>
        <Grip />
      </button>
    </div>
  );
}

// --- preview ghosts ------------------------------------------------------------------------
// One ghost per card: its real content plus a readout, sized like the card, flying in from anywhere on the screen to the spot where the card will land.

interface Ghost { key: string; x: number; y: number; w: number; h: number; card: ReportCard; wait: number; arrive: number; fx: number; fy: number; vx: number; vy: number }

// Spread points over the whole screen: one per cell of a 4 × 3 grid, cells shuffled, a random spot
// inside each, so the ghosts start from everywhere rather than one area.
function scatter(n: number): { x: number; y: number }[] {
  const cells = Array.from({ length: 12 }, (_, i) => i).sort(() => Math.random() - 0.5);
  return Array.from({ length: n }, (_, i) => {
    const c = cells[i % 12];
    return { x: (c % 4) * 360 + Math.random() * 300, y: 70 + Math.floor(c / 4) * 270 + Math.random() * 210 };
  });
}

// Readouts for the ghosts: a little bar chart, a trace and figures, made up fresh each time.
function ghostData() {
  const r = (lo: number, hi: number) => lo + Math.random() * (hi - lo);
  return {
    bars: Array.from({ length: 7 + Math.floor(r(0, 5)) }, () => r(0.15, 1)),
    trace: Array.from({ length: 14 }, () => r(0.1, 0.95)),
    nums: [`${Math.floor(r(10, 99))}.${Math.floor(r(0, 9))}%`, `0x${Math.floor(r(4096, 65535)).toString(16).toUpperCase()}`, `${Math.floor(r(100, 999))} MS`],
  };
}

function GhostReadout({ d }: { d: ReturnType<typeof ghostData> }) {
  const pts = d.trace.map((v, i) => `${(i / (d.trace.length - 1)) * 100},${(1 - v) * 30 + 2}`).join(' ');
  return (
    <div style={{ flex: 'none', display: 'flex', flexDirection: 'column', gap: 6, paddingTop: 8, borderTop: '1px solid rgba(143,208,255,0.18)' }}>
      <div style={{ display: 'flex', gap: 10, alignItems: 'flex-end', height: 34 }}>
        <div style={{ flex: 1, height: '100%', display: 'flex', alignItems: 'flex-end', gap: 3 }}>
          {d.bars.map((v, i) => <div key={i} style={{ flex: 1, height: `${v * 100}%`, background: i === d.bars.length - 1 ? 'var(--accent)' : 'var(--ink)', opacity: 0.85 }} />)}
        </div>
        <svg viewBox="0 0 100 34" preserveAspectRatio="none" style={{ flex: 1, height: '100%' }}>
          <polyline points={pts} fill="none" stroke="var(--ink)" strokeWidth={1.5} vectorEffect="non-scaling-stroke" />
        </svg>
      </div>
      <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 10, lineHeight: '12px', letterSpacing: '0.08em', color: 'var(--ink-label)', fontVariantNumeric: 'tabular-nums' }}>
        {d.nums.map((n) => <span key={n}>{n}</span>)}
      </div>
    </div>
  );
}

function GhostBox({ g }: { g: Ghost }) {
  const el = useRef<HTMLDivElement>(null);
  const data = useRef(ghostData()).current;
  useLayoutEffect(() => {
    const node = el.current;
    if (!node?.animate) return;
    // Each ghost comes in from a random direction along a random curve, every time, and settles
    // where its card will land.
    // Start and turn points are spread over the whole screen (see scatter), relative to the landing spot.
    const sx = g.fx - g.x, sy = g.fy - g.y, mx = g.vx - g.x, my = g.vy - g.y;
    const rot = (Math.random() - 0.5) * 14, sc = 0.45 + Math.random() * 0.3;
    const travel = Math.max(260, g.arrive - g.wait), fade = 260, total = travel + fade;
    node.animate({
      transform: [
        `translate(${sx.toFixed(1)}px, ${sy.toFixed(1)}px) rotate(${rot.toFixed(1)}deg) scale(${sc.toFixed(2)})`,
        `translate(${mx.toFixed(1)}px, ${my.toFixed(1)}px) rotate(${(rot * 0.4).toFixed(1)}deg) scale(${(sc + 0.3).toFixed(2)})`,
        'translate(0px, 0px) rotate(0deg) scale(1)',
      ],
      offset: [0, 0.45, 1],
    }, { duration: travel, delay: g.wait, easing: 'cubic-bezier(0.45, 0.05, 0.3, 1)', fill: 'both' });
    node.animate({ opacity: [0, 0.85, 0.85, 0], offset: [0, 0.06, travel / total, 1] }, { duration: total, delay: g.wait, easing: 'linear', fill: 'both' });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const c = g.card;
  // The ghost carries the card's real content, fainter, with a live-looking readout under it.
  return (
    <div ref={el} className="ghost" style={{ position: 'absolute', left: g.x, top: g.y, width: g.w, height: g.h, boxSizing: 'border-box', padding: '14px 16px', background: 'var(--preview-plate)', border: '1px solid rgba(143,208,255,0.35)', opacity: 0, display: 'flex', flexDirection: 'column', gap: 8, overflow: 'hidden', transformOrigin: 'center' }}>
      <div style={label}>{c.label}</div>
      <div style={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column', gap: c.kind === 'hbars' ? 10 : 8, overflow: 'hidden' }}>
        {c.kind === 'video' ? (
          <>
            <div style={{ flex: 1, minHeight: 0, background: 'repeating-linear-gradient(135deg, rgba(143,208,255,0.16) 0px, rgba(143,208,255,0.16) 8px, rgba(143,208,255,0.05) 8px, rgba(143,208,255,0.05) 16px)', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
              <div style={{ width: 0, height: 0, borderTop: '16px solid transparent', borderBottom: '16px solid transparent', borderLeft: '26px solid var(--ink)', marginLeft: 6 }} />
            </div>
            {c.title && <span style={{ ...body, flex: 'none' }}>{c.title}</span>}
          </>
        ) : <Body card={c} />}
      </div>
      <GhostReadout d={data} />
    </div>
  );
}

// --- the report layer ----------------------------------------------------------------------

export interface ReportHandle { tidy: () => void }

export const ReportLayer = forwardRef<ReportHandle, { motion: Motion }>(function ReportLayer({ motion }, ref) {
  const cards = useHud((s) => s.cards);
  const seq = useHud((s) => s.reportSeq);
  const closing = useHud((s) => s.closing);
  const [shown, setShown] = useState(0);
  const [ghosts, setGhosts] = useState<Ghost[]>([]);
  const [placed, setPlaced] = useState<Record<string, { x: number; y: number; moved: boolean }>>({});
  const [z, setZ] = useState<Record<string, number>>({});
  // Real heights of the fitted cards, measured once drawn.
  const [heights, setHeights] = useState<Record<string, number>>({});
  const onSize = useCallback((key: string, h: number) => setHeights((st) => (st[key] === h ? st : { ...st, [key]: h })), []);
  const zTop = useRef(20);
  const timers = useRef<number[]>([]);
  const landing = useRef(false);

  const later = (fn: () => void, ms: number) => { timers.current.push(window.setTimeout(fn, ms)); };
  const clearTimers = () => { timers.current.forEach(clearTimeout); timers.current = []; };

  // Cards line up from the left in columns: a video first (top left), then the rest in order,
  // each column filled top to bottom before the next one starts. Cards the user dragged stay put.
  const layout = useCallback((list: ReportCard[], keep: Record<string, { x: number; y: number; moved: boolean }>) => {
    const sized = list.map((card, i) => {
      const [dw, dh] = FIT.has(card.kind) ? fitSize(card, list.length) : SIZE[card.kind] || [300, 168];
      const key = card.id || `card-${i}`;
      return { card, i, key, w: card.w || dw, h: card.h || heights[key] || dh };
    });
    const order = sized.slice().sort((a, b) => (a.card.kind === 'video' ? 0 : 1) - (b.card.kind === 'video' ? 0 : 1) || a.i - b.i);
    const LEFT = 48, TOP = 96, BOTTOM = 826, GAP = 16;
    const taken: number[][] = [];
    const pos: Record<string, { x: number; y: number }> = {};
    let x = LEFT, y = TOP, colW = 0;
    for (const c of order) {
      const k = keep[c.key];
      if (k?.moved) { pos[c.key] = { x: k.x, y: k.y }; taken.push([k.x, k.y, c.w, c.h]); continue; }
      const blocked = (cx: number, cy: number) => cy + c.h > BOTTOM || hits([cx, cy, c.w, c.h], RETICLE, 0);
      if (y > TOP && blocked(x, y)) { x += colW + GAP; y = TOP; colW = 0; }
      let p = { x, y };
      if (x + c.w > 1440 - 24 || blocked(x, y) || taken.some((t) => hits([x, y, c.w, c.h], t))) p = freeSpot(c.w, c.h, x, y, taken);
      else { y += c.h + GAP; colW = Math.max(colW, c.w); }
      pos[c.key] = p;
      taken.push([p.x, p.y, c.w, c.h]);
    }
    return sized.map((c): Placed => ({ card: c.card, key: c.key, w: c.w, h: c.h, x: pos[c.key].x, y: pos[c.key].y, z: z[c.key] || 10 + c.i }));
  }, [z, heights]);

  // A new report: preview blink, then each card lands one after another.
  useEffect(() => {
    clearTimers();
    if (!cards.length) { setShown(0); setGhosts([]); return; }
    const quick = reduced();
    // Cards the user has placed stay put; the rest land near their usual spot, a little different each time.
    const jitter: Record<string, { x: number; y: number; moved: boolean }> = {};
    layout(cards, {}).forEach((p) => {
      const prev = placed[p.key];
      if (prev?.moved) jitter[p.key] = prev;
      else {
        const n = clamp(p.w, p.h, p.x, p.y);
        jitter[p.key] = { ...n, moved: false };
      }
    });
    setPlaced(jitter);
    setShown(0);
    const preview = !quick && motion.preview;
    // Ghosts fly to where their cards land, arriving just as each card appears (cards land left to right).
    const first = preview ? motion.speed * 1.7 : 160;
    if (preview) {
      const targets = layout(cards, jitter).sort((a, b) => a.x - b.x || a.y - b.y);
      const from = scatter(targets.length), via = scatter(targets.length);
      setGhosts(targets.map((p, k) => ({ key: p.key, x: p.x, y: p.y, w: p.w, h: p.h, card: p.card,
        wait: k * motion.speed * 0.06, arrive: first + k * motion.gap,
        fx: from[k].x - p.w / 2, fy: from[k].y - p.h / 2, vx: via[k].x - p.w / 2, vy: via[k].y - p.h / 2 })));
      later(() => setGhosts([]), first + targets.length * motion.gap + 500);
    } else setGhosts([]);
    landing.current = true;
    play('rise');
    later(() => {
      let k = 0;
      const land = () => {
        k++;
        setShown(k);
        play('pop', k, motion.speed);
        // Read the count live: a card appended while these land (the weather) lands in turn too.
        if (k < useHud.getState().cards.length) later(land, motion.gap);
        else { landing.current = false; later(() => play('done'), motion.speed + 80); }
      };
      land();
    }, quick ? 0 : first);
    return clearTimers;
    // A report re-enters only when a new one arrives.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [seq]);

  // Cards appended to the current report (ctx.hud.card) appear straight away.
  useEffect(() => { if (cards.length > shown && shown > 0 && !landing.current) setShown(cards.length); }, [cards.length, shown]);

  useEffect(() => { if (closing) play('clear'); }, [closing]);

  // Close the widgets two minutes (the briefing's: one) after they last changed or were touched.
  const [touched, setTouched] = useState(0);
  const closeAfter = useHud((s) => s.closeAfter);
  useEffect(() => {
    if (!cards.length) return;
    const t = window.setTimeout(() => useHud.getState().apply({ type: 'hud.clear' }), closeAfter || AUTO_CLOSE_MS);
    return () => clearTimeout(t);
  }, [cards, touched, closeAfter]);

  useImperativeHandle(ref, () => ({
    tidy: () => {
      setPlaced({});
      play('card');
      send({ type: 'hud.hold' });
    },
  }), []);

  const onMove = (key: string, x: number, y: number) => setPlaced((s) => ({ ...s, [key]: { x, y, moved: true } }));
  const onFront = (key: string) => setZ((s) => (s[key] === zTop.current ? s : { ...s, [key]: ++zTop.current }));

  const list = layout(cards, placed);
  // Cards land column by column, left to right.
  const order = list.slice().sort((a, b) => a.x - b.x || a.y - b.y);
  const visible = new Set(order.slice(0, shown).map((p) => p.key));

  return (
    <>
      <div aria-hidden="true" style={{ position: 'absolute', left: 0, top: 0, width: 1440, height: 900, zIndex: 1, pointerEvents: 'none' }}>
        {ghosts.map((g) => <GhostBox key={`${seq}-${g.key}`} g={g} />)}
      </div>
      <div onPointerDownCapture={() => setTouched((n) => n + 1)} style={{ position: 'absolute', left: 0, top: 0, width: 1440, height: 900, zIndex: 2, opacity: closing ? 0 : 1, transition: 'opacity 0.22s ease-out', pointerEvents: 'none' }}>
        {list.filter((p) => visible.has(p.key)).map((p) => (
          <Card key={`${seq}-${p.key}`} p={p} motion={motion} onMove={onMove} onFront={onFront} onSize={onSize} />
        ))}
      </div>
    </>
  );
});

export function TaskCard() {
  const task = useHud((s) => s.task);
  const el = useRef<HTMLDivElement>(null);
  const shownOnce = useRef(false);
  useEffect(() => {
    if (task && !shownOnce.current) { shownOnce.current = true; play('dock'); window.setTimeout(() => play('card'), 250); }
    if (!task) shownOnce.current = false;
  }, [task]);
  if (!task) return null;
  const pct = Math.round(task.progress * 100);
  const sec = task.elapsed ?? 0;
  return (
    <div ref={el} className="card" data-card="task" style={{ position: 'absolute', left: 48, top: 350, zIndex: 3, width: 324, boxSizing: 'border-box', padding: '14px 16px', border: '1px solid rgba(143,208,255,0.75)', background: 'rgba(5,9,15,0.86)', boxShadow: '0 0 14px rgba(110,180,255,0.25), inset 0 0 18px rgba(110,180,255,0.06)', display: 'flex', flexDirection: 'column', gap: 8 }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 11, lineHeight: '16px', fontWeight: 600, letterSpacing: '0.1em', color: 'var(--ink-label)' }}>
        <span>REPORT // ACTIVE</span>
        <span style={{ fontVariantNumeric: 'tabular-nums' }}>{`${String(Math.floor(sec / 60)).padStart(2, '0')}:${String(sec % 60).padStart(2, '0')}`}</span>
      </div>
      <span style={{ fontFamily: 'var(--font-display)', fontSize: 28, lineHeight: '30px', fontWeight: 700, letterSpacing: '0.02em' }}>{task.title}</span>
      <span style={{ fontSize: 12, lineHeight: '18px', color: 'var(--ink-body)' }}>{task.step}</span>
      <div role="progressbar" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100} style={{ height: 10, background: 'repeating-linear-gradient(90deg, rgba(143,208,255,0.22) 0px, rgba(143,208,255,0.22) 6px, transparent 6px, transparent 9px)', overflow: 'hidden' }}>
        <div style={{ width: `${pct}%`, height: 10, background: 'repeating-linear-gradient(90deg, var(--ink) 0px, var(--ink) 6px, transparent 6px, transparent 9px)', transition: 'width 0.35s ease-out' }} />
      </div>
      <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 11, lineHeight: '16px', letterSpacing: '0.08em', color: 'var(--ink-label)' }}>
        <span>{task.sources ?? 1} SOURCE{(task.sources ?? 1) === 1 ? '' : 'S'}</span>
        <span>{task.source}</span>
      </div>
    </div>
  );
}
