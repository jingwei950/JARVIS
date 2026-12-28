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
// A story opened up by voice: a focus view over the dimmed HUD, with time to read it.
const FOCUS = { x: 260, y: 100, w: 920, h: 700 };
const READ_CLOSE_MS = 300_000;
const plainCard = (c: ReportCard): ReportCard => { const { expanded: _e, loading: _l, article: _a, ...rest } = c; void _e; void _l; void _a; return rest; };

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

const reading: CSSProperties = { fontSize: 13, lineHeight: '22px', color: 'var(--ink-body)', maxWidth: 820 };
const icon: CSSProperties = { width: 14, height: 14, fill: 'none', stroke: 'currentColor', strokeWidth: 1.6, strokeLinecap: 'round', strokeLinejoin: 'round' };

function ArticleBody({ card }: { card: ReportCard }) {
  const art = card.article;
  const paras = art?.paragraphs || [];
  const words = paras.join(' ').split(/\s+/).length;
  const meta = [art?.source || card.source, art?.published].filter(Boolean).join(' · ').toUpperCase();
  const title = art?.title || card.title;
  return (
    <>
      {title && <span style={{ ...display(40), lineHeight: '42px', flex: 'none', display: '-webkit-box', WebkitLineClamp: 3, WebkitBoxOrient: 'vertical', overflow: 'hidden' }}>{title}</span>}
      <div className="jv-row" style={{ flex: 'none' }}>
        <span>{meta || 'ARTICLE'}</span>
        <span style={{ fontVariantNumeric: 'tabular-nums' }}>{card.loading ? <>READING<span className="bl">_</span></> : paras.length ? `≈${Math.max(1, Math.round(words / 200))} MIN READ` : ''}</span>
      </div>
      {art?.image && (
        <div style={{ position: 'relative', flex: 'none', height: 200, background: 'rgba(143,208,255,0.05)', overflow: 'hidden' }}>
          <img src={art.image} alt="" referrerPolicy="no-referrer" onError={(e) => { e.currentTarget.parentElement!.style.display = 'none'; }} style={{ position: 'absolute', inset: 0, width: '100%', height: '100%', objectFit: 'cover' }} />
        </div>
      )}
      {/* The text scrolls; dragging the card is from its header. */}
      <div className="jv-scroll" style={{ flex: 1, minHeight: 0, overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: 12, paddingRight: 12, userSelect: 'text' }}>
        {!card.loading && art?.via && <span style={{ ...body, color: 'var(--ink-label)' }}>{art.summary ? `${art.via}’s page couldn’t be read here, so this is a summary of the story from a web search.` : art.related ? `${art.via}’s page couldn’t be read here, so this is related coverage from ${art.source || 'another outlet'}.` : `${art.via}’s page couldn’t be read here, so this is the same story from ${art.source || 'another outlet'}.`}</span>}
        {card.loading && card.body && <span style={reading}>{card.body}</span>}
        {card.loading && <div className="jv-progress jv-progress--busy" role="progressbar" aria-label="Reading the article"><i /></div>}
        {!card.loading && paras.map((t, i) => t.startsWith('## ')
          ? <span key={i} style={{ fontSize: 14, lineHeight: '22px', fontWeight: 600, color: 'var(--ink)', marginTop: 6 }}>{t.slice(3)}</span>
          : <p key={i} style={{ ...reading, margin: 0 }}>{t}</p>)}
        {!card.loading && !paras.length && card.body && <span style={reading}>{card.body}</span>}
        {!card.loading && art?.error && <span style={{ ...body, color: 'var(--ink-label)' }}>Couldn’t read all of it here: {art.error}.</span>}
      </div>
    </>
  );
}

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

// Plays muted as soon as it lands (the user's choice); the controls unmute it.
function AutoVideo({ src, style }: { src: string; style: CSSProperties }) {
  const v = useRef<HTMLVideoElement>(null);
  useEffect(() => {
    const el = v.current;
    if (!el) return;
    el.muted = true;
    el.play().catch(() => undefined);
  }, [src]);
  return <video ref={v} src={src} autoPlay muted controls loop playsInline preload="auto" style={style} />;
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
// The JARVIS HUD design's preview, as designed: nine faint cards (bar charts, figures, a picture,
// text) scattered at random over the screen blink in one after another, each fading in from its top
// edge down while drifting outward from the middle, then fade away as the real cards land.

interface Ghost { x: number; y: number; w: number; h: number; kind: 'bars' | 'stat' | 'text' | 'img'; bars: number[]; stat: string }

const GHOST_KINDS: Ghost['kind'][] = ['bars', 'stat', 'bars', 'img', 'text', 'bars', 'stat', 'text', 'bars'];
const GHOST_STATS = ['≈86', 'S$26', '41 H'];

function makeGhosts(): Ghost[] {
  const boxes: number[][] = [], out: Ghost[] = [];
  let ns = 0;
  GHOST_KINDS.forEach((kind, i) => {
    const w = Math.round(kind === 'stat' ? 150 + Math.random() * 30 : 170 + Math.random() * 70);
    const h = Math.round(kind === 'text' ? 104 + Math.random() * 20 : 112 + Math.random() * 44);
    let best = [110, 104], least = Infinity;
    for (let n = 0; n < 30 && least > 0; n++) {
      const x = 110 + Math.random() * (1010 - w), y = 104 + Math.random() * (530 - h);
      let hit = 0;
      boxes.forEach((b) => {
        const ox = Math.min(x + w, b[0] + b[2]) - Math.max(x, b[0]) + 16, oy = Math.min(y + h, b[1] + b[3]) - Math.max(y, b[1]) + 16;
        if (ox > 0 && oy > 0) hit += ox * oy;
      });
      if (hit < least) { least = hit; best = [x, y]; }
    }
    boxes.push([best[0], best[1], w, h]);
    const bars = kind === 'bars' ? Array.from({ length: 4 + (i % 2) }, () => Math.round(22 + Math.random() * 74)) : [];
    out.push({ x: Math.round(best[0]), y: Math.round(best[1]), w, h, kind, bars, stat: kind === 'stat' ? GHOST_STATS[ns++ % GHOST_STATS.length] : '' });
  });
  return out;
}

function GhostBox({ g, i, motion }: { g: Ghost; i: number; motion: Motion }) {
  const el = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const node = el.current;
    if (!node?.animate) return;
    let ox = (g.x + g.w / 2 - 720) / 720, oy = (g.y + g.h / 2 - 450) / 450;
    const ol = Math.hypot(ox, oy);
    if (ol < 0.08) { ox = 0; oy = -1; } else { ox /= ol; oy /= ol; }
    const far = motion.travel * 0.5, dur = motion.speed * 1.1, wait = i * motion.speed * 0.13;
    node.animate({ opacity: [0, 0.8, 0.8, 0], offset: [0, 0.12, 0.6, 1] }, { duration: dur, delay: wait, easing: 'ease-in-out' });
    node.animate({ transform: [`translate(${(-ox * far).toFixed(1)}px, ${(-oy * far).toFixed(1)}px) scale(0.97)`, `translate(${(ox * far * 0.5).toFixed(1)}px, ${(oy * far * 0.5).toFixed(1)}px) scale(1)`] }, { duration: dur, delay: wait, easing: 'cubic-bezier(0.22, 0.61, 0.36, 1)', fill: 'backwards' });
    node.animate(maskFrames(), { duration: dur * 0.55, delay: wait, easing: 'cubic-bezier(0.3, 0.4, 0.4, 1)', fill: 'backwards' });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const line = (w: string, h = 3, c = 'rgba(207,228,247,0.55)') => <div style={{ flex: 'none', width: w, height: h, background: c }} />;
  return (
    <div ref={el} style={{ position: 'absolute', left: g.x, top: g.y, width: g.w, height: g.h, boxSizing: 'border-box', padding: '10px 12px', background: 'rgba(70,120,180,0.2)', opacity: 0, display: 'flex', flexDirection: 'column', gap: 8, overflow: 'hidden' }}>
      {line('58%', 4, 'rgba(156,195,230,0.75)')}
      {g.kind === 'bars' && (
        <div style={{ flex: 1, minHeight: 0, display: 'flex', alignItems: 'flex-end', gap: 8, padding: '0 6px' }}>
          {g.bars.map((b, j) => <div key={j} style={{ flex: 1, height: `${b}%`, background: '#EAF4FF' }} />)}
        </div>
      )}
      {g.kind === 'stat' && (<><span style={{ fontFamily: "'Barlow Condensed', 'Arial Narrow', sans-serif", fontWeight: 700, fontSize: 44, lineHeight: '46px' }}>{g.stat}</span>{line('82%')}{line('54%')}</>)}
      {g.kind === 'text' && (<>{line('70%', 9, '#EAF4FF')}{line('96%')}{line('88%')}{line('92%')}{line('61%')}</>)}
      {g.kind === 'img' && <div style={{ flex: 1, minHeight: 0, background: 'repeating-linear-gradient(135deg, rgba(143,208,255,0.34) 0px, rgba(143,208,255,0.34) 8px, rgba(143,208,255,0.1) 8px, rgba(143,208,255,0.1) 16px)' }} />}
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
      const key = card.id || `card-${i}`;
      const [dw, dh] = FIT.has(card.kind) ? fitSize(card, list.length) : SIZE[card.kind] || [300, 168];
      return { card, i, key, w: card.w || dw, h: card.h || heights[key] || dh };
    });
    const rank = (c: ReportCard) => (c.kind === 'video' ? 0 : 1);
    const order = sized.slice().sort((a, b) => rank(a.card) - rank(b.card) || a.i - b.i);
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
    setGhosts(preview ? makeGhosts() : []);
    if (preview) later(() => setGhosts([]), motion.speed * 2.14 + 300);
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
    }, quick ? 0 : preview ? motion.speed * 0.8 : 160);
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
    const reading = cards.some((c) => c.expanded);
    const wait = reading ? Math.max(READ_CLOSE_MS, closeAfter || 0) : closeAfter || AUTO_CLOSE_MS;
    const t = window.setTimeout(() => useHud.getState().apply({ type: 'hud.clear' }), wait);
    return () => clearTimeout(t);
  }, [cards, touched, closeAfter]);

  // JARVIS keeps track of which widgets are up, so "the second one" still means the one on screen.
  useEffect(() => { send({ type: 'hud.shown', ids: cards.map((c) => c.id).filter((i): i is string => !!i), more: cards.filter((c) => !c.id).length }); }, [cards]);

  useImperativeHandle(ref, () => ({
    tidy: () => {
      setPlaced({});
      play('card');
      send({ type: 'hud.hold' });
    },
  }), []);

  const onMove = (key: string, x: number, y: number) => setPlaced((s) => ({ ...s, [key]: { x, y, moved: true } }));
  const onFront = (key: string) => setZ((s) => (s[key] === zTop.current ? s : { ...s, [key]: ++zTop.current }));

  // A story in focus keeps its small card's place on the board (hidden while the focus view is up).
  const list = layout(cards.map((c) => (c.expanded ? plainCard(c) : c)), placed);

  // The focus view: opens from the card's own spot and goes back to it.
  const opened = cards.find((c) => c.expanded);
  const [focus, setFocus] = useState<{ card: ReportCard; key: string; from: number[] } | null>(null);
  const [leaving, setLeaving] = useState(false);
  useEffect(() => {
    if (opened) {
      const key = opened.id || '';
      const p = list.find((q) => q.key === key);
      const from = p ? [p.x, p.y, p.w, heights[key] || p.h] : [FOCUS.x + FOCUS.w / 2 - 150, FOCUS.y + FOCUS.h / 2 - 80, 300, 160];
      setFocus((f) => (f && f.key === key ? { ...f, card: opened } : { card: opened, key, from }));
      setLeaving(false);
    } else if (focus) setLeaving(true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [opened]);
  const closeFocus = () => {
    if (!focus) return;
    setLeaving(true);
    play('clear');
    useHud.getState().apply({ type: 'hud.report', cards: [plainCard(focus.card)], append: true, replace_only: true });
    if (focus.card.id) send({ type: 'hud.collapse', id: focus.card.id });
  };
  // Cards land column by column, left to right.
  const order = list.slice().sort((a, b) => a.x - b.x || a.y - b.y);
  const visible = new Set(order.slice(0, shown).map((p) => p.key));

  return (
    <>
      <div aria-hidden="true" style={{ position: 'absolute', left: 0, top: 0, width: 1440, height: 900, zIndex: 1, pointerEvents: 'none' }}>
        {ghosts.map((g, i) => <GhostBox key={`${seq}-${i}`} g={g} i={i} motion={motion} />)}
      </div>
      <div onPointerDownCapture={() => setTouched((n) => n + 1)} style={{ position: 'absolute', left: 0, top: 0, width: 1440, height: 900, zIndex: 2, opacity: closing ? 0 : 1, transition: 'opacity 0.22s ease-out', pointerEvents: 'none' }}>
        {list.filter((p) => visible.has(p.key)).map((p) => (
          <div key={`${seq}-${p.key}`} style={{ visibility: focus?.key === p.key ? 'hidden' : undefined }}>
            <Card p={p} motion={motion} onMove={onMove} onFront={onFront} onSize={onSize} />
          </div>
        ))}
      </div>
      {focus && <FocusView key={focus.key} card={focus.card} from={focus.from} leaving={leaving} onClose={closeFocus} onGone={() => { setFocus(null); setLeaving(false); }} />}
    </>
  );
});

// --- focus view ------------------------------------------------------------------------------
// A news story opened up by voice, like a picture in a viewer: the HUD dims, the card grows from
// where it sits to the middle of the screen, its text wipes in top-down, the border is drawn and it
// pulses once. Closing (voice, CLOSE, Esc, or a click outside) shrinks it back into its card.

function FocusView({ card, from, leaving, onClose, onGone }: { card: ReportCard; from: number[]; leaving: boolean; onClose: () => void; onGone: () => void }) {
  const el = useRef<HTMLDivElement>(null);
  const shade = useRef<HTMLDivElement>(null);
  const { x, y, w, h } = FOCUS;
  const toFrom = () => {
    const [fx, fy, fw, fh] = from;
    return `translate(${(fx + fw / 2 - (x + w / 2)).toFixed(1)}px, ${(fy + fh / 2 - (y + h / 2)).toFixed(1)}px) scale(${(fw / w).toFixed(3)}, ${(fh / h).toFixed(3)})`;
  };
  useLayoutEffect(() => {
    const node = el.current;
    if (!node?.animate || reduced()) return;
    const speed = MOTION.speed;
    shade.current?.animate({ opacity: [0, 1] }, { duration: speed * 0.6, easing: 'ease-out' });
    node.animate({ transform: [toFrom(), 'none'] }, { duration: speed * 0.85, easing: 'cubic-bezier(0.22, 0.61, 0.36, 1)' });
    const ink = node.querySelector<HTMLElement>('[data-ink]'), edge = node.querySelector<SVGPathElement>('[data-edge]');
    const glow = node.querySelector<HTMLElement>('[data-glow]'), halo = node.querySelector<HTMLElement>('[data-halo]');
    const wipe: KeyframeAnimationOptions = { duration: speed * 0.9, delay: speed * 0.6, easing: 'cubic-bezier(0.3, 0.4, 0.4, 1)', fill: 'backwards' };
    if (ink) { ink.animate({ opacity: [0, 1, 1], offset: [0, 0.5, 1] }, wipe); ink.animate(maskFrames(), wipe); }
    if (edge?.getTotalLength) {
      const len = Math.ceil(edge.getTotalLength()) + 2;
      edge.animate({ strokeDasharray: [`${len} ${len}`, `${len} ${len}`], strokeDashoffset: [len, 0] }, { duration: speed * 1.1, delay: speed * 0.5, easing: 'cubic-bezier(0.4, 0, 0.3, 1)', fill: 'backwards' });
    }
    halo?.animate({ opacity: [0, 1] }, { duration: speed * 0.5, delay: speed * 1.3, easing: 'ease-out', fill: 'backwards' });
    glow?.animate({ opacity: [0, 1, 0], offset: [0, 0.3, 1] }, { duration: speed, delay: speed * 1.4, easing: 'ease-out' });
    play('rise');
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  useEffect(() => {
    if (!leaving) return;
    const node = el.current;
    if (!node?.animate || reduced()) { onGone(); return; }
    const speed = MOTION.speed;
    node.querySelector<HTMLElement>('[data-ink]')?.animate({ opacity: [1, 0] }, { duration: speed * 0.25, fill: 'forwards' });
    shade.current?.animate({ opacity: [1, 0] }, { duration: speed * 0.6, easing: 'ease-in', fill: 'forwards' });
    const a = node.animate({ transform: ['none', toFrom()], opacity: [1, 1, 0], offset: [0, 0.85, 1] } as PropertyIndexedKeyframes, { duration: speed * 0.7, delay: speed * 0.1, easing: 'cubic-bezier(0.4, 0, 0.6, 1)', fill: 'forwards' });
    a.onfinish = onGone;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [leaving]);
  useEffect(() => {
    const esc = (e: globalThis.KeyboardEvent) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', esc);
    return () => window.removeEventListener('keydown', esc);
  }, [onClose]);

  return (
    <div style={{ position: 'absolute', left: 0, top: 0, width: 1440, height: 900, zIndex: 30, pointerEvents: leaving ? 'none' : 'auto' }}>
      <div ref={shade} onPointerDown={onClose} aria-hidden="true" style={{ position: 'absolute', inset: 0, background: 'radial-gradient(ellipse 60% 60% at 50% 50%, rgba(3,6,11,0.78) 0%, rgba(2,4,8,0.9) 100%)' }} />
      <div ref={el} role="dialog" aria-modal="true" aria-label={card.title || card.label}
        style={{ position: 'absolute', left: x, top: y, width: w, height: h, boxSizing: 'border-box', padding: '18px 24px 16px', background: 'var(--plate)', display: 'flex', flexDirection: 'column', transformOrigin: '50% 50%' }}>
        <div data-halo="1" aria-hidden="true" style={{ position: 'absolute', inset: -1, boxShadow: 'var(--halo)', pointerEvents: 'none' }} />
        <svg aria-hidden="true" viewBox={`0 0 ${w} ${h}`} style={{ position: 'absolute', left: -1, top: -1, width: w, height: h, overflow: 'visible', pointerEvents: 'none' }}>
          <path data-edge="1" d={`M0.5 0.5H${w - 0.5}V${h - 0.5}H0.5V0`} style={{ fill: 'none', stroke: 'var(--frame)', strokeWidth: 1 }} />
        </svg>
        <div data-glow="1" aria-hidden="true" style={{ position: 'absolute', inset: -1, border: '1px solid var(--glow-hot)', boxShadow: 'var(--pulse)', opacity: 0, pointerEvents: 'none' }} />
        <div data-ink="1" style={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column', gap: 12 }}>
          <div style={{ flex: 'none', display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12 }}>
            <span style={{ ...label, paddingRight: 0 }}>{card.label}</span>
            <button type="button" data-close="1" className="jv-chip" onClick={onClose} style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
              CLOSE
              <svg aria-hidden="true" viewBox="0 0 24 24" style={icon}><path d="M6 6l12 12M18 6L6 18" /></svg>
            </button>
          </div>
          <ArticleBody card={card} />
          <div style={{ flex: 'none', display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12, paddingTop: 12, borderTop: '1px solid var(--line-soft)' }}>
            <span style={{ fontSize: 11, lineHeight: '16px', letterSpacing: '0.08em', color: 'var(--ink-label)' }}>SAY “OPEN IT” TO READ IN YOUR BROWSER · “CLOSE IT” TO GO BACK</span>
            {card.id && (
              <button type="button" className="jv-chip" onClick={() => { play('card'); send({ type: 'hud.open', id: card.id! }); }} style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
                OPEN
                <svg aria-hidden="true" viewBox="0 0 24 24" style={icon}><path d="M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5" /></svg>
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

export function TaskCard() {
  const live = useHud((s) => s.task);
  const el = useRef<HTMLDivElement>(null);
  const shownOnce = useRef(false);
  // As in the HUD design: the card glides in like the report cards, and when the work is done it
  // drops away (the "out" animation) before it goes.
  const [task, setTask] = useState(live);
  const [leaving, setLeaving] = useState(false);
  useEffect(() => {
    if (live) { setTask(live); setLeaving(false); return; }
    if (!task) return;
    setLeaving(true);
    const t = window.setTimeout(() => { setTask(null); setLeaving(false); }, 420);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [live]);
  useEffect(() => {
    if (task && !shownOnce.current) { shownOnce.current = true; play('dock'); window.setTimeout(() => play('card'), 250); }
    if (!task) shownOnce.current = false;
  }, [task]);
  useLayoutEffect(() => {
    if (task && el.current && !el.current.dataset.entered) {
      el.current.dataset.entered = '1';
      enter(el.current, 210, 425, MOTION);
    }
  }, [task]);
  if (!task) return null;
  const pct = Math.round(task.progress * 100);
  const sec = task.elapsed ?? 0;
  return (
    <div ref={el} className={leaving ? 'out' : undefined} data-card="task" style={{ position: 'absolute', left: 48, top: 350, zIndex: 3, width: 324, boxSizing: 'border-box', padding: '14px 16px', border: '1px solid rgba(143,208,255,0.75)', background: 'rgba(5,9,15,0.86)', boxShadow: '0 0 14px rgba(110,180,255,0.25), inset 0 0 18px rgba(110,180,255,0.06)', display: 'flex', flexDirection: 'column', gap: 8 }}>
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
