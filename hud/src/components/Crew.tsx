// The crew: personal agents JARVIS made for the user, each with its own name, job and colour.
//
// The overview puts them round the reticle like a hexagon, each wired to JARVIS in its own
// colour. Tapping one (or saying "open Chrono") drills in: the screen takes on that agent's
// colour, the reticle shows its name, and the agent's own view fills the screen. The coding
// agent's view is the multi-agent board of Claude Code tasks.
import { useEffect, useState, type CSSProperties, type ReactElement } from 'react';
import { useHud } from '../store';
import { CREW_COLORS, type CrewAgent, type CrewRole } from '../api/types';
import { AgentsBoard, BoardBack, BoardTitle } from './Agents';

const CX = 720, CY = 430, RING = 236;
const POD_W = 284, POD_H = 156;
const ELL = { whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' } as const;
const ROLE: Record<CrewRole, string> = {
  calendar: 'CALENDAR', email: 'EMAIL', coding: 'CODING', home: 'HOME', research: 'RESEARCH', custom: 'CUSTOM',
};
const USES: Record<CrewRole, string[]> = {
  calendar: ['GOOGLE CALENDAR', 'REMINDERS'], email: ['GMAIL', 'CONTACTS'], coding: ['CLAUDE CODE', 'GITHUB'],
  home: ['CHU LAI', 'WEATHER'], research: ['WEB SEARCH', 'OBSIDIAN'], custom: ['WEB SEARCH'],
};

const go = (view: string) => {
  useHud.setState((s) => ({ crew: { ...s.crew, view } }));
  try { history.replaceState(null, '', '#' + (view || 'crew')); } catch { /* sandboxed */ }
};

const label: CSSProperties = { fontSize: 10, lineHeight: '12px', letterSpacing: '0.12em', color: 'var(--ink-label)' };

function Status({ a }: { a: CrewAgent }) {
  if (a.status === 'working') {
    return (
      <span style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 10, fontWeight: 600, letterSpacing: '0.12em', color: a.color }}>
        <i className="bl" style={{ width: 6, height: 6, background: a.color, display: 'block' }} />WORKING
      </span>
    );
  }
  return (
    <span className="jv-tag" style={{ padding: '2px 6px', fontSize: 10, whiteSpace: 'nowrap', ...(a.status === 'needs' ? { borderColor: a.color, color: a.color } : { color: 'var(--ink-label)' }) }}>
      {a.status === 'needs' ? 'NEEDS YOU' : 'IDLE'}
    </span>
  );
}

function Facts({ facts, size = 22 }: { facts: [string, string][]; size?: number }) {
  return (
    <div style={{ display: 'grid', gridTemplateColumns: `repeat(${facts.length}, 1fr)`, gap: 8 }}>
      {facts.map(([k, v]) => (
        <div key={k} style={{ display: 'flex', flexDirection: 'column', gap: 2, minWidth: 0 }}>
          <span style={{ fontFamily: 'var(--font-display)', fontWeight: 700, fontSize: size, lineHeight: `${size}px`, fontVariantNumeric: 'tabular-nums', ...ELL }}>{v}</span>
          <span style={label}>{k}</span>
        </div>
      ))}
    </div>
  );
}

function Pod({ a, x, y, i }: { a: CrewAgent; x: number; y: number; i: number }) {
  return (
    <button className="jv-card card" onClick={() => go(a.id)} aria-label={`Open ${a.name}, ${ROLE[a.role].toLowerCase()} agent`}
      style={{ position: 'absolute', left: x, top: y, width: POD_W, height: POD_H, textAlign: 'left', font: 'inherit', color: 'var(--ink)', gap: 8,
        padding: '12px 14px', cursor: 'pointer', animationDelay: `${0.1 * i}s`, borderColor: a.status === 'needs' ? a.color : undefined,
        boxShadow: `var(--halo), 0 0 28px -10px ${a.color}` }}>
      <i aria-hidden="true" style={{ position: 'absolute', left: -1, right: -1, top: -1, height: 2, background: a.color }} />
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
        <span style={label}>{ROLE[a.role]} AGENT</span>
        <Status a={a} />
      </div>
      <span className="jv-title" style={{ fontSize: 30, lineHeight: '30px', color: a.color, ...ELL }}>{a.name}</span>
      <span style={{ fontSize: 12, lineHeight: '17px', color: 'var(--ink-body)', ...ELL }}>{a.now}</span>
      <Facts facts={a.facts} />
    </button>
  );
}

function NewPod({ x, y, i, w = POD_W, h = POD_H }: { x: number; y: number; i: number; w?: number; h?: number }) {
  return (
    <button className="card" onClick={() => go('new')}
      style={{ position: 'absolute', left: x, top: y, width: w, height: h, boxSizing: 'border-box', border: '1px dashed var(--line-control)',
        background: 'transparent', color: 'var(--ink-label)', font: 'inherit', display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', gap: 8, cursor: 'pointer', animationDelay: `${0.1 * i}s` }}>
      <span style={{ fontFamily: 'var(--font-display)', fontWeight: 700, fontSize: 40, lineHeight: '40px', color: 'var(--ink)' }}>+</span>
      <span style={{ fontSize: 11, fontWeight: 600, letterSpacing: '0.12em' }}>NEW AGENT</span>
      <span style={{ fontSize: 11, color: 'var(--ink-muted)' }}>or say “make me an agent for…”</span>
    </button>
  );
}

// Six panels round the reticle, three each side, like the multi-agent board: each panel is
// that agent's own small UI (a day strip for the calendar, triage counts for email, live
// tasks for coding...), wired to the ring in the agent's colour.
const PW = 372, PH = 224;
const SLOT = [
  { x: 48, y: 96, deg: 216 }, { x: 48, y: 336, deg: 180 }, { x: 48, y: 576, deg: 144 },
  { x: 1020, y: 96, deg: -36 }, { x: 1020, y: 336, deg: 0 }, { x: 1020, y: 576, deg: 36 },
];

function MiniCalendar({ a }: { a: CrewAgent }) {
  const H0 = 8, H1 = 21, W = PW - 32;
  const x = (h: number) => ((h - H0) / (H1 - H0)) * W;
  return (
    <>
      <div style={{ position: 'relative', height: 64 }}>
        {[9, 12, 15, 18].map((h) => (
          <span key={h} style={{ position: 'absolute', left: x(h), top: 0, bottom: 0, borderLeft: '1px solid var(--line-soft)' }}>
            <span style={{ position: 'absolute', bottom: -14, left: 2, ...label, fontSize: 9 }}>{((h + 11) % 12) + 1}{h < 12 ? 'A' : 'P'}</span>
          </span>
        ))}
        {EVENTS.map((e) => (
          <i key={e.title} title={e.title} style={{ position: 'absolute', left: x(e.from) + 1, width: x(e.to) - x(e.from) - 2, top: 10, height: 40, display: 'block',
            border: `1px solid ${e.mine ? a.color : 'var(--line-control)'}`, background: e.mine ? `color-mix(in srgb, ${a.color} 22%, transparent)` : 'var(--plate-chip)' }} />
        ))}
        <i style={{ position: 'absolute', left: x(15.33), top: 2, height: 56, width: 2, background: a.color }} />
      </div>
      <div style={{ marginTop: 12, display: 'flex', alignItems: 'baseline', gap: 10 }}>
        <span style={label}>NEXT</span>
        <span style={{ fontSize: 13, fontWeight: 600 }}>4:00 PM</span>
        <span style={{ fontSize: 12, color: 'var(--ink-body)', ...ELL }}>Lumiere sync, moved from 3:00</span>
      </div>
    </>
  );
}

function MiniEmail({ a }: { a: CrewAgent }) {
  return (
    <>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: 8 }}>
        {[['NEED YOU', '3', true], ['HANDLED', '14', false], ['FYI', '5', false]].map(([k, v, hot]) => (
          <div key={k as string} style={{ border: `1px solid ${hot ? a.color : 'var(--line-soft)'}`, padding: '6px 8px', display: 'flex', flexDirection: 'column', gap: 2 }}>
            <span style={{ fontFamily: 'var(--font-display)', fontWeight: 700, fontSize: 26, lineHeight: '26px', color: hot ? a.color : 'var(--ink)' }}>{v}</span>
            <span style={{ ...label, fontSize: 9 }}>{k}</span>
          </div>
        ))}
      </div>
      {MAIL.slice(0, 3).map((m) => (
        <div key={m.from} style={{ display: 'flex', gap: 10, fontSize: 11, lineHeight: '15px' }}>
          <span style={{ fontWeight: 600, width: 118, flex: 'none', ...ELL }}>{m.from}</span>
          <span style={{ color: 'var(--ink-body)', ...ELL }}>{m.subject}</span>
        </div>
      ))}
    </>
  );
}

function MiniCoding({ a }: { a: CrewAgent }) {
  const tasks = useHud((s) => s.agents.items).slice(0, 4);
  const PH5 = ['read', 'plan', 'edit', 'test', 'ship'];
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 9 }}>
      {tasks.map((t) => {
        const at = PH5.indexOf(t.phase);
        return (
          <div key={t.id} style={{ display: 'grid', gridTemplateColumns: '150px 1fr 44px', gap: 10, alignItems: 'center' }}>
            <span style={{ fontSize: 11, ...ELL }}><span style={{ color: t.status === 'running' || t.status === 'awaiting' ? a.color : 'var(--ink-label)' }}>{t.id}</span> {t.title}</span>
            <span style={{ display: 'grid', gridTemplateColumns: 'repeat(5, 1fr)', gap: 2 }}>
              {PH5.map((p, i) => {
                const done = t.status === 'done' || (t.status === 'running' && i < at);
                const now = t.status === 'running' && i === at;
                return <b key={p} className={now ? 'bl' : undefined} style={{ display: 'block', height: 4, background: now ? a.color : done ? 'var(--ink)' : 'var(--track)' }} />;
              })}
            </span>
            <span style={{ fontSize: 10, letterSpacing: '0.08em', textAlign: 'right', color: t.status === 'awaiting' ? a.color : 'var(--ink-label)' }}>
              {t.status === 'running' ? t.phase.toUpperCase() : t.status === 'awaiting' ? 'OK?' : t.status === 'done' ? (t.pr ? '#' + t.pr : 'DONE') : t.status.slice(0, 5).toUpperCase()}
            </span>
          </div>
        );
      })}
    </div>
  );
}

const DEVICES = [['AIRCON', 'BEDROOM', '24°C', true], ['PURIFIER', 'LIVING', 'AUTO', true], ['FAN', 'STUDY', 'OFF', false], ['LIGHT', 'KITCHEN', '60%', true]] as const;
function MiniHome({ a }: { a: CrewAgent }) {
  return (
    <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8 }}>
      {DEVICES.map(([d, room, v, on]) => (
        <div key={d} style={{ border: `1px solid ${on ? a.color : 'var(--line-soft)'}`, padding: '6px 8px', display: 'flex', justifyContent: 'space-between', alignItems: 'baseline' }}>
          <span style={{ display: 'flex', flexDirection: 'column' }}><span style={{ fontSize: 11, fontWeight: 600 }}>{d}</span><span style={{ ...label, fontSize: 9 }}>{room}</span></span>
          <span style={{ fontFamily: 'var(--font-display)', fontWeight: 700, fontSize: 20, color: on ? 'var(--ink)' : 'var(--ink-muted)' }}>{v}</span>
        </div>
      ))}
    </div>
  );
}

const SOURCES = [['openai.com/blog', 1], ['anthropic.com/news', 1], ['the-decoder.com', 0.7], ['arxiv.org/list/cs.AI', 0.35], ['news.ycombinator.com', 0]] as const;
function MiniResearch({ a }: { a: CrewAgent }) {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 7 }}>
      {SOURCES.map(([src, p]) => (
        <div key={src} className="jv-hbar" style={{ gap: 10 }}>
          <span style={{ flex: '0 0 160px', ...ELL }}>{src}</span>
          <div style={{ height: 6 }}><b className="bx" style={{ height: 6, width: `${p * 100}%`, background: p < 1 && p > 0 ? a.color : 'var(--ink)' }} /></div>
          <em style={{ flex: '0 0 34px', fontSize: 10, color: 'var(--ink-label)' }}>{p === 1 ? 'READ' : p ? Math.round(p * 100) + '%' : '—'}</em>
        </div>
      ))}
    </div>
  );
}

const MINI: Record<CrewRole, (p: { a: CrewAgent }) => ReactElement> = {
  calendar: MiniCalendar, email: MiniEmail, coding: MiniCoding, home: MiniHome, research: MiniResearch,
  custom: ({ a }) => <Facts facts={a.facts} />,
};

function Panel({ a, i }: { a: CrewAgent; i: number }) {
  const s = SLOT[i];
  const Mini = MINI[a.role];
  return (
    <section className="jv-card card" onClick={() => go(a.id)} role="button" tabIndex={0} aria-label={`Open ${a.name}`}
      onKeyDown={(e) => { if (e.key === 'Enter') go(a.id); }}
      style={{ position: 'absolute', left: s.x, top: s.y, width: PW, height: PH, gap: 12, cursor: 'pointer', overflow: 'hidden', animationDelay: `${0.1 * i}s`,
        borderColor: `color-mix(in srgb, ${a.color} 55%, var(--frame))`, boxShadow: `var(--halo), 0 0 30px -12px ${a.color}` }}>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
        <span style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
          <span style={{ background: a.color, color: 'var(--ground)', fontSize: 10, fontWeight: 600, letterSpacing: '0.08em', padding: '1px 5px' }}>A-{String(i + 1).padStart(2, '0')}</span>
          <span style={{ fontSize: 11, fontWeight: 600, letterSpacing: '0.12em', ...ELL }}><span style={{ color: a.color }}>{a.name}</span> <span style={{ color: 'var(--ink-label)' }}>// {ROLE[a.role]}</span></span>
        </span>
        <Status a={a} />
      </div>
      <Mini a={a} />
    </section>
  );
}

function Overview({ crew }: { crew: CrewAgent[] }) {
  const shown = crew.slice(0, 6);
  const working = shown.filter((a) => a.status === 'working').length;
  const needs = shown.filter((a) => a.status === 'needs').length;
  const ring = (deg: number, r = RING) => ({ x: CX + r * Math.cos((deg * Math.PI) / 180), y: CY + r * Math.sin((deg * Math.PI) / 180) });
  return (
    <>
      <div className="card" style={{ position: 'absolute', left: 48, top: 30, display: 'flex', flexDirection: 'column', gap: 2 }}>
        <span style={{ fontSize: 11, lineHeight: '16px', fontWeight: 600, letterSpacing: '0.14em' }}>JARVIS // CREW</span>
        <span style={{ fontSize: 11, lineHeight: '16px', letterSpacing: '0.14em', color: 'var(--ink-label)' }}>
          {shown.length} AGENTS // {working} WORKING // {needs} NEED YOU
        </span>
      </div>
      <svg width={1440} height={900} aria-hidden="true" style={{ position: 'absolute', inset: 0, pointerEvents: 'none' }}>
        <g style={{ transformOrigin: `${CX}px ${CY}px`, animation: 'spin 120s linear infinite' }}>
          <circle cx={CX} cy={CY} r={RING + 16} fill="none" stroke="var(--line-control)" strokeDasharray="1 7" />
        </g>
        {shown.map((a, i) => {
          const s = SLOT[i];
          const left = i < 3;
          const card = { x: left ? s.x + PW : s.x, y: s.y + PH / 2 };
          const elbow = { x: card.x + (left ? 24 : -24), y: card.y };
          const p = ring(s.deg, RING + 2);
          const r = (s.deg * Math.PI) / 180;
          return (
            <g key={a.id}>
              <path className="dr" pathLength={680} d={`M${card.x} ${card.y} L${elbow.x} ${elbow.y} L${p.x.toFixed(1)} ${p.y.toFixed(1)}`} fill="none" stroke={a.color} strokeOpacity={a.status === 'idle' ? 0.45 : 0.9} style={{ animationDelay: `${0.1 * i + 0.3}s` }} />
              <rect x={card.x - 3} y={card.y - 3} width={6} height={6} fill={a.color} />
              <path d={`M${CX + RING * Math.cos(r - 0.36)} ${CY + RING * Math.sin(r - 0.36)} A${RING} ${RING} 0 0 1 ${CX + RING * Math.cos(r + 0.36)} ${CY + RING * Math.sin(r + 0.36)}`}
                fill="none" stroke={a.color} strokeWidth={5} strokeOpacity={a.status === 'idle' ? 0.35 : 1} />
              <circle className={a.status === 'working' ? 'bl' : undefined} cx={p.x} cy={p.y} r={4} fill={a.color} />
            </g>
          );
        })}
      </svg>
      {shown.map((a, i) => {
        const t = ring(SLOT[i].deg, RING - 22);
        return (
          <span key={a.id + 't'} className="jv-tag card" style={{ position: 'absolute', left: t.x, top: t.y, transform: `translate(${i < 3 ? '0' : '-100%'}, -50%)`,
            padding: '2px 6px', fontSize: 10, background: 'var(--plate)', borderColor: a.color, whiteSpace: 'nowrap', animationDelay: `${0.1 * i + 0.6}s`, pointerEvents: 'none' }}>
            <span style={{ color: a.color }}>A-{String(i + 1).padStart(2, '0')}</span> {a.name}
          </span>
        );
      })}
      {shown.map((a, i) => <Panel key={a.id} a={a} i={i} />)}
      {shown.length < 6 && (() => { const s = SLOT[shown.length]; return <NewPod x={s.x} y={s.y} i={shown.length} w={PW} h={PH} />; })()}
      <div className="card" style={{ position: 'absolute', left: 470, width: 500, top: 800, textAlign: 'center', ...label, animationDelay: '.7s' }}>
        TAP AN AGENT OR SAY “OPEN {shown[0]?.name || 'AGENT'}”
      </div>
    </>
  );
}

function Back({ a }: { a?: CrewAgent }) {
  return (
    <div style={{ position: 'absolute', left: 48, top: 28, display: 'flex', alignItems: 'center', gap: 14, zIndex: 6 }}>
      <button className="jv-chip" onClick={() => go('crew')} style={{ height: 34 }}>‹ CREW</button>
      {a && (
        <span style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
          <span style={{ fontSize: 11, lineHeight: '16px', fontWeight: 600, letterSpacing: '0.14em' }}><span style={{ color: a.color }}>{a.name}</span> // {ROLE[a.role]} AGENT</span>
          <span style={{ fontSize: 11, lineHeight: '16px', letterSpacing: '0.14em', color: 'var(--ink-label)', ...ELL, maxWidth: 520 }}>{a.now.toUpperCase()}</span>
        </span>
      )}
    </div>
  );
}

function LogCard({ a, style }: { a: CrewAgent; style: CSSProperties }) {
  return (
    <section className="jv-card card" style={{ position: 'absolute', gap: 10, overflow: 'hidden', animationDelay: '.3s', ...style }}>
      <span className="jv-card__head">WHAT {a.name} DID // TODAY</span>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
        {a.log.map((l, i) => (
          <div key={i} style={{ display: 'flex', gap: 12, fontSize: 12, lineHeight: '17px' }}>
            <span style={{ color: 'var(--ink-muted)', fontVariantNumeric: 'tabular-nums', flex: 'none' }}>{new Date(l.t * 1000).toTimeString().slice(0, 5)}</span>
            <span style={{ color: i === 0 ? 'var(--ink)' : 'var(--ink-body)' }}>{l.text}</span>
          </div>
        ))}
      </div>
    </section>
  );
}

const EVENTS = [
  { from: 9, to: 9.75, title: 'Standup', where: 'Zoom', mine: false },
  { from: 10.5, to: 12, title: 'Design review', where: 'Room 4', mine: false },
  { from: 12.25, to: 13.25, title: 'Lunch', where: 'Held by CHRONO', mine: true },
  { from: 14, to: 15, title: 'Quarterly review', where: 'Bayview', mine: false },
  { from: 16, to: 16.5, title: 'Lumiere sync', where: 'Moved by CHRONO', mine: true },
  { from: 18.5, to: 20, title: 'Gym', where: 'Held by CHRONO', mine: true },
];

function CalendarView({ a }: { a: CrewAgent }) {
  const H0 = 8, H1 = 21, W = 996 - 32;
  const x = (h: number) => ((h - H0) / (H1 - H0)) * W;
  const now = 15.33;
  return (
    <>
      <section className="jv-card card" style={{ position: 'absolute', left: 48, top: 96, width: 996, height: 230, gap: 12 }}>
        <span className="jv-card__head">TODAY // WEDNESDAY 9 DECEMBER</span>
        <div style={{ position: 'relative', height: 150 }}>
          {Array.from({ length: H1 - H0 + 1 }, (_, i) => (
            <span key={i} style={{ position: 'absolute', left: x(H0 + i), top: 0, bottom: 0, borderLeft: '1px solid var(--line-soft)' }}>
              <span style={{ position: 'absolute', bottom: -2, left: 4, ...label, whiteSpace: 'nowrap' }}>{((H0 + i + 11) % 12) + 1}{H0 + i < 12 ? 'A' : 'P'}</span>
            </span>
          ))}
          {EVENTS.map((e, i) => (
            <div key={e.title} className="card" style={{ position: 'absolute', left: x(e.from) + 2, width: x(e.to) - x(e.from) - 4, top: 8 + (i % 2) * 52, height: 80,
              boxSizing: 'border-box', padding: '8px 10px', border: `1px solid ${e.mine ? a.color : 'var(--line-control)'}`,
              background: e.mine ? `color-mix(in srgb, ${a.color} 18%, var(--plate))` : 'var(--plate)', overflow: 'hidden', animationDelay: `${0.06 * i + 0.2}s` }}>
              <div style={{ fontSize: 12, fontWeight: 600, ...ELL }}>{e.title}</div>
              <div style={{ fontSize: 11, color: e.mine ? a.color : 'var(--ink-label)', ...ELL }}>{e.where}</div>
            </div>
          ))}
          <i style={{ position: 'absolute', left: x(now), top: -6, bottom: 14, width: 2, background: a.color }} />
          <span style={{ position: 'absolute', left: x(now) + 6, top: -8, fontSize: 10, letterSpacing: '0.12em', color: a.color }}>NOW</span>
        </div>
      </section>
      <section className="jv-card card" style={{ position: 'absolute', left: 48, top: 350, width: 420, gap: 10, animationDelay: '.15s' }}>
        <span className="jv-card__head">NEXT // IN 40 MIN</span>
        <span className="jv-title" style={{ fontSize: 34, lineHeight: '34px' }}>LUMIERE SYNC</span>
        <span className="jv-body">4:00 to 4:30 PM, Zoom. Moved from 3:00 PM so the quarterly review can run over.</span>
        <Facts facts={a.facts} size={30} />
      </section>
      <LogCard a={a} style={{ left: 492, top: 350, width: 520, height: 230 }} />
    </>
  );
}

const MAIL = [
  { from: 'Harbor Law Group', subject: 'Engagement letter for review', tag: 'NEEDS YOU', hot: true },
  { from: 'Sheila Tan', subject: 'Thursday check-in agenda', tag: 'NEEDS YOU', hot: true },
  { from: 'DBS Bank', subject: 'Card statement for November', tag: 'NEEDS YOU', hot: true },
  { from: 'Canva', subject: 'Your export is ready', tag: 'ARCHIVED', hot: false },
  { from: 'Lumiere Studio', subject: 'Re: launch kickoff time', tag: 'REPLY DRAFTED', hot: false },
  { from: 'GitHub', subject: '[JARVIS] PR 2 review', tag: 'LABELLED', hot: false },
  { from: 'Webinar Weekly', subject: 'Last chance to register', tag: 'ARCHIVED', hot: false },
];

function EmailView({ a }: { a: CrewAgent }) {
  return (
    <>
      <div className="card" style={{ position: 'absolute', left: 48, top: 104, width: 640, display: 'flex', gap: 48 }}>
        {[['NEED YOU', '3', true], ['HANDLED TODAY', '14', false], ['DRAFTS', '2', false], ['FYI', '5', false]].map(([k, v, hot]) => (
          <div key={k as string} style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
            <span style={{ fontFamily: 'var(--font-display)', fontWeight: 700, fontSize: 64, lineHeight: '64px', color: hot ? a.color : 'var(--ink)' }}>{v}</span>
            <span style={label}>{k}</span>
          </div>
        ))}
      </div>
      <section className="jv-card card" style={{ position: 'absolute', left: 48, top: 216, width: 640, gap: 0, padding: 0, animationDelay: '.15s' }}>
        <span className="jv-card__head" style={{ padding: '14px 16px 10px' }}>INBOX // TRIAGED BY {a.name}</span>
        {MAIL.map((m, i) => (
          <div key={i} style={{ display: 'grid', gridTemplateColumns: '170px 1fr auto', gap: 16, alignItems: 'center', padding: '10px 16px', borderTop: '1px solid var(--line-soft)' }}>
            <span style={{ fontSize: 12, fontWeight: 600, ...ELL }}>{m.from}</span>
            <span style={{ fontSize: 12, color: 'var(--ink-body)', ...ELL }}>{m.subject}</span>
            <span className="jv-tag" style={{ padding: '2px 6px', fontSize: 10, whiteSpace: 'nowrap', ...(m.hot ? { borderColor: a.color, color: a.color } : { color: 'var(--ink-label)' }) }}>{m.tag}</span>
          </div>
        ))}
      </section>
      <LogCard a={a} style={{ left: 712, top: 216, width: 340, height: 330 }} />
    </>
  );
}

function GenericView({ a }: { a: CrewAgent }) {
  return (
    <>
      <section className="jv-card card" style={{ position: 'absolute', left: 48, top: 96, width: 420, gap: 12 }}>
        <span className="jv-card__head">{ROLE[a.role]} // RIGHT NOW</span>
        <span className="jv-title" style={{ fontSize: 30, lineHeight: '32px' }}>{a.now}</span>
        <Facts facts={a.facts} size={34} />
      </section>
      <LogCard a={a} style={{ left: 48, top: 330, width: 420, height: 240 }} />
    </>
  );
}

function Detail({ a }: { a: CrewAgent }) {
  // Everything inside takes on this agent's colour.
  return (
    <div style={{ position: 'absolute', inset: 0, ['--accent' as string]: a.color }}>
      {a.role === 'coding' ? (
        <BoardTitle.Provider value={`${a.name} // CODING AGENT`}>
          <BoardBack.Provider value={() => go('crew')}>
            <div style={{ position: 'absolute', inset: 0 }}><AgentsBoard /></div>
          </BoardBack.Provider>
        </BoardTitle.Provider>
      ) : (
        <>
          <Back a={a} />
          {a.role === 'calendar' ? <CalendarView a={a} /> : a.role === 'email' ? <EmailView a={a} /> : <GenericView a={a} />}
          <section className="jv-card card" style={{ position: 'absolute', left: 1068, top: 96, width: 324, gap: 10, animationDelay: '.2s' }}>
            <span className="jv-card__head">{a.name} // CAN USE</span>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
              {a.uses.map((u) => <span key={u} className="jv-tag" style={{ fontSize: 10, padding: '2px 6px' }}>{u}</span>)}
            </div>
            <span className="jv-body" style={{ color: 'var(--ink-label)' }}>{a.instructions}</span>
          </section>
        </>
      )}
    </div>
  );
}

function Create() {
  const [name, setName] = useState('ECHO');
  const [role, setRole] = useState<CrewRole>('research');
  const [color, setColor] = useState(CREW_COLORS[4]);
  const [text, setText] = useState('Keep an eye on AI news and give me three headlines each morning.');
  const preview: CrewAgent = { id: 'preview', name: name.toUpperCase() || 'NAME', role, color, status: 'idle', now: 'Ready when you are', facts: [['TASKS', '0'], ['TODAY', '0']], uses: USES[role], instructions: text, log: [] };
  const create = () => {
    const id = name.toLowerCase().replace(/[^a-z0-9]+/g, '') || 'agent';
    useHud.setState((s) => ({ crew: { view: 'crew', items: [...s.crew.items.filter((c) => c.id !== id), { ...preview, id, log: [{ t: Date.now() / 1000, text: 'Created by JARVIS.' }] }] } }));
  };
  return (
    <div style={{ position: 'absolute', inset: 0, ['--accent' as string]: color }}>
      <Back />
      <section className="jv-panel card" style={{ position: 'absolute', left: 48, top: 96, width: 560 }}>
        <div className="jv-panel__head">NEW AGENT // JARVIS WILL SET IT UP</div>
        <div className="jv-panel__body" style={{ gap: 18 }}>
          <label style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
            <span style={label}>NAME</span>
            <input className="jv-input" value={name} maxLength={14} onChange={(e) => setName(e.target.value.toUpperCase())} style={{ fontFamily: 'var(--font-display)', fontSize: 28, height: 44, fontWeight: 700, color }} />
          </label>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            <span style={label}>JOB</span>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
              {(Object.keys(ROLE) as CrewRole[]).map((r) => (
                <button key={r} className="jv-chip" aria-pressed={role === r} onClick={() => setRole(r)} style={{ height: 30 }}>{ROLE[r]}</button>
              ))}
            </div>
          </div>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            <span style={label}>COLOUR</span>
            <div style={{ display: 'flex', gap: 10 }}>
              {CREW_COLORS.map((c) => (
                <button key={c} aria-label={`Colour ${c}`} aria-pressed={color === c} onClick={() => setColor(c)}
                  style={{ width: 34, height: 34, padding: 0, background: c, border: color === c ? '2px solid var(--ink-white)' : '1px solid var(--line-control)', outline: color === c ? `1px solid ${c}` : 'none', outlineOffset: 3 }} />
              ))}
            </div>
          </div>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            <span style={label}>CAN USE</span>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
              {USES[role].map((u) => <span key={u} className="jv-tag" style={{ fontSize: 10, padding: '2px 6px', borderColor: color }}>{u}</span>)}
            </div>
          </div>
          <label style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
            <span style={label}>WHAT IT LOOKS AFTER</span>
            <textarea className="jv-input" value={text} onChange={(e) => setText(e.target.value)} rows={3} style={{ height: 'auto', resize: 'none', lineHeight: '20px', padding: '6px 2px' }} />
          </label>
        </div>
        <div className="jv-panel__foot" style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
          <span style={{ fontSize: 11, color: 'var(--ink-muted)' }}>Or say “make me a research agent called Echo, in violet”.</span>
          <button className="jv-chip" onClick={create} style={{ borderColor: color }}>CREATE {name || 'AGENT'}</button>
        </div>
      </section>
      <div style={{ position: 'absolute', left: 660, top: 96, ...label }}>PREVIEW</div>
      <Pod a={preview} x={660} y={118} i={0} />
    </div>
  );
}

export function CrewLayer() {
  const { items, view } = useHud((s) => s.crew);
  const agents = useHud((s) => s.agents.items);
  // The coding agent's live numbers come from its Claude Code tasks.
  const crew = items.map((c) => {
    if (c.role !== 'coding') return c;
    const running = agents.filter((a) => a.status === 'running').length;
    const waiting = agents.filter((a) => a.status === 'awaiting').length;
    return { ...c, status: (running ? 'working' : waiting ? 'needs' : 'idle') as CrewAgent['status'],
      now: running ? `${running} Claude Code tasks running` : c.now,
      facts: [['RUNNING', String(running)], ['NEED OK', String(waiting)], ['FILES', String(agents.reduce((n, a) => n + a.files, 0))]] as [string, string][] };
  });
  useEffect(() => {
    const on = () => { const h = location.hash.slice(1); if (h && h !== view) useHud.setState((s) => ({ crew: { ...s.crew, view: h === 'crew' ? 'crew' : h } })); };
    window.addEventListener('hashchange', on);
    return () => window.removeEventListener('hashchange', on);
  }, [view]);
  if (!view) return null;
  const focus = crew.find((c) => c.id === view);
  return (
    <div key={view} style={{ position: 'absolute', inset: 0 }}>
      {view === 'new' ? <Create /> : focus ? <Detail a={focus} /> : <Overview crew={crew} />}
    </div>
  );
}
