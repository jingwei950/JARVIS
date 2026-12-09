// Multi-agent mode: the Claude Code sessions JARVIS is running, around the reticle.
//
// Each agent gets a card in one of six slots (three each side). A thin line runs from the
// card to the ring around the reticle, where the agent's arc fills as it moves through
// READ, PLAN, EDIT, TEST and SHIP. The accent marks only what is live or needs you:
// the LIVE badge, the arc of the agent that is working, and a brief waiting for your OK.
// Animations are the design board's own: fade, draw, blink, spin, flash and the busy bar.
import { createContext, useContext, useEffect, useState } from 'react';
import { send } from '../api/socket';
import { useHud } from '../store';
import { AGENT_PHASES, type AgentInfo, type AgentsLayout } from '../api/types';

const CX = 720, CY = 430;      // the reticle's home centre on the 1440 x 900 stage
const RING = 236;              // radius of the agent ring
const CARD_W = 336, CARD_H = 224;
const SLOTS = [                // left column top to bottom, then the right column
  { x: 48, y: 96, side: -1, deg: 216 }, { x: 48, y: 336, side: -1, deg: 180 }, { x: 48, y: 576, side: -1, deg: 144 },
  { x: 1056, y: 96, side: 1, deg: -36 }, { x: 1056, y: 336, side: 1, deg: 0 }, { x: 1056, y: 576, side: 1, deg: 36 },
];
const ARC = 44;                // degrees of ring each agent owns

const pt = (deg: number, r = RING) => {
  const a = (deg * Math.PI) / 180;
  return { x: CX + r * Math.cos(a), y: CY + r * Math.sin(a) };
};
const arcPath = (deg: number, span: number, r = RING) => {
  const a = pt(deg - span / 2, r), b = pt(deg + span / 2, r);
  return `M${a.x.toFixed(1)} ${a.y.toFixed(1)} A${r} ${r} 0 0 1 ${b.x.toFixed(1)} ${b.y.toFixed(1)}`;
};
/** Where an agent's line leaves its card, bends, and meets the ring. */
const wire = (i: number) => {
  const s = SLOTS[i];
  const card = { x: s.side < 0 ? s.x + CARD_W : s.x, y: s.y + CARD_H / 2 };
  const elbow = { x: card.x + s.side * 28, y: card.y };
  const ring = pt(s.deg, RING + 2);
  return { s, card, elbow, ring };
};
const clock = (s: number) => {
  s = Math.max(0, Math.floor(s));
  const m = Math.floor(s / 60), r = s % 60;
  return (m < 10 ? '0' : '') + m + ':' + (r < 10 ? '0' : '') + r;
};

/** Seconds since an agent started, ticking once a second while it runs. */
function useNow(): number {
  const [now, setNow] = useState(() => Date.now() / 1000);
  useEffect(() => {
    const t = window.setInterval(() => setNow(Date.now() / 1000), 1000);
    return () => window.clearInterval(t);
  }, []);
  return now;
}

const STATUS: Record<AgentInfo['status'], string> = {
  awaiting: 'NEEDS YOUR OK', queued: 'QUEUED', running: 'WORKING', done: 'DONE', failed: 'FAILED', stopped: 'STOPPED',
};

function progress(a: AgentInfo): number {
  if (a.status === 'done') return 1;
  if (a.status === 'awaiting' || a.status === 'queued') return 0;
  const i = AGENT_PHASES.indexOf(a.phase);
  return Math.max(0, i) / AGENT_PHASES.length + (a.status === 'running' ? 0.5 / AGENT_PHASES.length : 0);
}

function Phases({ a }: { a: AgentInfo }) {
  const at = AGENT_PHASES.indexOf(a.phase);
  return (
    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(5, 1fr)', gap: 6 }}>
      {AGENT_PHASES.map((p, i) => {
        const done = a.status === 'done' || (a.status !== 'awaiting' && a.status !== 'queued' && i < at);
        const now = a.status === 'running' && i === at;
        const failed = a.status === 'failed' && i === at;
        return (
          <div key={p} style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
            <div className={'jv-progress' + (now ? ' jv-progress--busy' : '')} style={{ height: 6 }}>
              {done && <i style={{ height: 6 }} />}
              {now && <i style={{ height: 6, background: 'repeating-linear-gradient(90deg, var(--accent) 0px, var(--accent) 6px, transparent 6px, transparent 9px)' }} />}
              {failed && <i style={{ height: 6, width: '100%', background: 'repeating-linear-gradient(90deg, var(--accent) 0px, var(--accent) 6px, transparent 6px, transparent 9px)' }} />}
            </div>
            <span style={{ fontSize: 10, lineHeight: '12px', letterSpacing: '0.1em', color: now || done ? 'var(--ink)' : 'var(--ink-muted)' }}>{p.toUpperCase()}</span>
          </div>
        );
      })}
    </div>
  );
}

function Fact({ k, v }: { k: string; v: React.ReactNode }) {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 2, minWidth: 0 }}>
      <span style={{ fontSize: 10, lineHeight: '12px', letterSpacing: '0.1em', color: 'var(--ink-label)' }}>{k}</span>
      <span style={{ fontSize: 13, lineHeight: '16px', fontWeight: 600, fontVariantNumeric: 'tabular-nums', whiteSpace: 'nowrap' }}>{v}</span>
    </div>
  );
}

function AgentCard({ a, slot, i, now }: { a: AgentInfo; slot: (typeof SLOTS)[number]; i: number; now: number }) {
  const live = a.status === 'running';
  const secs = live && a.started ? now - a.started : a.seconds;
  const ellipsis = { whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' } as const;
  return (
    <section
      className="jv-card card"
      aria-label={`${a.id} ${a.title}, ${STATUS[a.status]}`}
      style={{
        position: 'absolute', left: slot.x, top: slot.y, width: CARD_W, height: CARD_H, overflow: 'hidden',
        gap: 10, animationDelay: `${0.12 * i}s`,
        borderColor: a.status === 'awaiting' ? 'var(--accent)' : undefined,
      }}
    >
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
        <span className="jv-card__head" style={{ padding: 0, ...ellipsis }}>
          <span style={{ color: 'var(--ink)' }}>{a.id}</span> // {a.repo}
        </span>
        {live ? (
          <span style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 11, fontWeight: 600, letterSpacing: '0.1em', color: 'var(--accent)' }}>
            <i className="bl" style={{ width: 6, height: 6, background: 'var(--accent)', display: 'block' }} />LIVE
          </span>
        ) : (
          <span className="jv-tag" style={{ padding: '2px 6px', fontSize: 10, ...(a.status === 'awaiting' ? { borderColor: 'var(--accent)', color: 'var(--accent)' } : a.status === 'done' ? {} : { color: 'var(--ink-label)' }) }}>
            {STATUS[a.status]}
          </span>
        )}
      </div>
      <div className="jv-title" style={{ fontSize: 26, lineHeight: '26px', ...ellipsis }}>{a.title}</div>

      {a.status === 'awaiting' ? (
        <>
          <div className="jv-body" style={{ flex: 1, overflow: 'hidden', display: '-webkit-box', WebkitLineClamp: 4, WebkitBoxOrient: 'vertical' }}>{a.brief}</div>
          <div style={{ display: 'flex', gap: 8 }}>
            <button className="jv-chip" style={{ borderColor: 'var(--accent)', whiteSpace: 'nowrap' }} onClick={() => send({ type: 'agent.approve', id: a.id })}>GO AHEAD</button>
            <button className="jv-chip" onClick={() => send({ type: 'agent.cancel', id: a.id })}>CANCEL</button>
            <span style={{ marginLeft: 'auto', alignSelf: 'center', fontSize: 10, letterSpacing: '0.1em', color: 'var(--ink-muted)' }}>OR SAY “GO AHEAD”</span>
          </div>
        </>
      ) : (
        <>
          <Phases a={a} />
          {a.status !== 'running' ? (
            <div className="jv-body" style={{ height: 38, overflow: 'hidden', display: '-webkit-box', WebkitLineClamp: 2, WebkitBoxOrient: 'vertical' }}>{a.result || a.brief}</div>
          ) : (
            <div style={{ height: 38, display: 'flex', flexDirection: 'column', gap: 0 }}>
              <div style={{ fontSize: 12, lineHeight: '19px', ...ellipsis }}>
                <span style={{ color: 'var(--accent)' }}>›</span> {a.action || 'Waiting for a free slot'}
              </div>
              {a.steps.slice(-1).map((s) => (
                <div key={s.t} style={{ fontSize: 11, lineHeight: '19px', color: 'var(--ink-muted)', ...ellipsis }}>
                  {clock(s.t - (a.started || s.t))}&nbsp; {s.tool} {s.detail}
                </div>
              ))}
            </div>
          )}
          <div style={{ display: 'grid', gridTemplateColumns: '0.8fr 1.3fr 1fr 1fr', gap: 8, borderTop: '1px solid var(--line-soft)', paddingTop: 8 }}>
            <Fact k="FILES" v={a.files} />
            <Fact k="LINES" v={<>+{a.added} <span style={{ color: 'var(--ink-label)' }}>−{a.removed}</span></>} />
            <Fact k="TESTS" v={a.tests ? `${a.tests.passed}/${a.tests.total}` : '—'} />
            <Fact k={a.pr ? 'PR' : 'TIME'} v={a.pr ? `#${a.pr}` : clock(secs)} />
          </div>
        </>
      )}
      {a.status === 'done' && <div className="fl" aria-hidden="true" style={{ position: 'absolute', inset: 0, background: 'var(--ink)', pointerEvents: 'none' }} />}
    </section>
  );
}

/** Lines from each card to the ring, each agent's arc, and its tag on the ring. */
function Wiring({ agents }: { agents: AgentInfo[] }) {
  return (
    <svg width={1440} height={900} viewBox="0 0 1440 900" aria-hidden="true" style={{ position: 'absolute', left: 0, top: 0, pointerEvents: 'none', overflow: 'visible' }}>
      {/* A slow outer tick ring, turning with the board's own spin */}
      <g style={{ transformOrigin: `${CX}px ${CY}px`, animation: 'spin 90s linear infinite' }}>
        <circle cx={CX} cy={CY} r={RING + 18} fill="none" stroke="var(--line-control)" strokeWidth={1} strokeDasharray="1 7" />
      </g>
      <circle cx={CX} cy={CY} r={RING} fill="none" stroke="var(--line-soft)" strokeWidth={1} />
      {agents.map((a, i) => {
        const { s, card, elbow, ring } = wire(i);
        const hot = a.status === 'running' || a.status === 'awaiting';
        const stroke = hot ? 'var(--accent)' : 'var(--frame)';
        const p = progress(a);
        return (
          <g key={a.id}>
            <path className="dr" pathLength={680} d={`M${card.x} ${card.y} L${elbow.x} ${elbow.y} L${ring.x.toFixed(1)} ${ring.y.toFixed(1)}`}
              fill="none" stroke={stroke} strokeWidth={1} strokeOpacity={hot ? 0.9 : 0.7} style={{ animationDelay: `${0.12 * i + 0.3}s` }} />
            <rect x={card.x - 3} y={card.y - 3} width={6} height={6} fill={stroke} />
            {/* The agent's share of the ring: track, then progress */}
            <path d={arcPath(s.deg, ARC)} fill="none" stroke="var(--track)" strokeWidth={6} />
            <path d={s.side < 0 ? arcPath(s.deg, ARC) : arcPath(s.deg, ARC)} pathLength={100} fill="none"
              stroke={a.status === 'failed' ? 'var(--ink-muted)' : hot ? 'var(--accent)' : 'var(--ink)'} strokeWidth={6}
              strokeDasharray={`${(p * 100).toFixed(1)} 100`} style={{ transition: 'stroke-dasharray .6s cubic-bezier(.16,1,.3,1)' }} />
            <circle className={a.status === 'running' ? 'bl' : undefined} cx={ring.x} cy={ring.y} r={3.5} fill={hot ? 'var(--accent)' : 'var(--ink)'} />
          </g>
        );
      })}
    </svg>
  );
}

/** Small tags on the ring naming each agent, like the labels on a wiring diagram. */
function RingTags({ agents }: { agents: AgentInfo[] }) {
  return (
    <>
      {agents.map((a, i) => {
        const s = SLOTS[i];
        const at = pt(s.deg, RING - 22);
        return (
          <span key={a.id} className="jv-tag card" style={{
            position: 'absolute', left: at.x, top: at.y, transform: `translate(${s.side < 0 ? '0' : '-100%'}, -50%)`,
            padding: '2px 6px', fontSize: 10, lineHeight: '14px', background: 'var(--plate)', whiteSpace: 'nowrap',
            borderColor: a.status === 'running' || a.status === 'awaiting' ? 'var(--accent)' : 'var(--line-control)',
            animationDelay: `${0.12 * i + 0.6}s`, pointerEvents: 'none',
          }}>
            <span style={{ color: a.status === 'running' || a.status === 'awaiting' ? 'var(--accent)' : 'var(--ink-label)' }}>{a.id}</span> {a.title}
          </span>
        );
      })}
    </>
  );
}

function Stats({ agents, doneToday, style, size = 44 }: { agents: AgentInfo[]; doneToday: number; style?: React.CSSProperties; size?: number }) {
  const running = agents.filter((a) => a.status === 'running').length;
  const waiting = agents.filter((a) => a.status === 'awaiting').length;
  const files = agents.reduce((n, a) => n + a.files, 0);
  const cost = agents.reduce((n, a) => n + a.cost, 0);
  const cells: [string, string, boolean][] = [
    ['TASKS DONE', String(doneToday), false],
    ['WORKING', String(running), false],
    ['FILES CHANGED', String(files), false],
    ['≈ COST USD', cost.toFixed(2), false],
    ['NEED YOUR OK', String(waiting), waiting > 0],
  ];
  return (
    <div className="card" style={{ position: 'absolute', left: 400, width: 640, top: 716, display: 'flex', justifyContent: 'space-between', animationDelay: '.5s', ...style }}>
      {cells.map(([k, v, hot]) => (
        <div key={k} style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 2 }}>
          <span style={{ fontFamily: 'var(--font-display)', fontWeight: 700, fontSize: size, lineHeight: `${size}px`, fontVariantNumeric: 'tabular-nums', color: hot ? 'var(--accent)' : 'var(--ink)' }}>{v}</span>
          <span style={{ fontSize: 10, lineHeight: '12px', letterSpacing: '0.12em', color: 'var(--ink-label)' }}>{k}</span>
        </div>
      ))}
    </div>
  );
}

// ---------------------------------------------------------------------------------------
// Layouts. ORBIT: cards in two columns wired to the ring. LANES: one row per agent, like a
// mission timeline, with the reticle docked. SATELLITES: small pods all the way round the
// reticle. DECK: a stack of agents on the left and the chosen one's live log on the right.

const HOT = (a: AgentInfo) => a.status === 'running' || a.status === 'awaiting';
const ELL = { whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' } as const;

/** The board's title: JARVIS's own, or the coding agent's name when opened from the crew. */
export const BoardTitle = createContext('JARVIS // MULTI-AGENT MODE');
/** Set when the board is opened from the crew: a way back. */
export const BoardBack = createContext<(() => void) | null>(null);

function Header({ agents, extra }: { agents: AgentInfo[]; extra?: string }) {
  const title = useContext(BoardTitle);
  const running = agents.filter((a) => a.status === 'running').length;
  return (
    <div className="card" style={{ position: 'absolute', left: 48, top: 30, display: 'flex', flexDirection: 'column', gap: 2 }}>
      <span style={{ fontSize: 11, lineHeight: '16px', fontWeight: 600, letterSpacing: '0.14em' }}>{title}</span>
      <span style={{ fontSize: 11, lineHeight: '16px', letterSpacing: '0.14em', color: 'var(--ink-label)' }}>
        {running} OF {agents.length} AGENTS IN PARALLEL // {extra || 'CLAUDE CODE'}
      </span>
    </div>
  );
}

function Badge({ a }: { a: AgentInfo }) {
  if (a.status === 'running') {
    return (
      <span style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 11, fontWeight: 600, letterSpacing: '0.1em', color: 'var(--accent)', flex: 'none' }}>
        <i className="bl" style={{ width: 6, height: 6, background: 'var(--accent)', display: 'block' }} />LIVE
      </span>
    );
  }
  return (
    <span className="jv-tag" style={{ padding: '2px 6px', fontSize: 10, flex: 'none', whiteSpace: 'nowrap', ...(a.status === 'awaiting' ? { borderColor: 'var(--accent)', color: 'var(--accent)' } : a.status === 'done' ? {} : { color: 'var(--ink-label)' }) }}>
      {STATUS[a.status]}
    </span>
  );
}

function Approve({ a }: { a: AgentInfo }) {
  return (
    <div style={{ display: 'flex', gap: 8, pointerEvents: 'auto' }}>
      <button className="jv-chip" style={{ borderColor: 'var(--accent)', whiteSpace: 'nowrap', height: 28 }} onClick={() => send({ type: 'agent.approve', id: a.id })}>GO AHEAD</button>
      <button className="jv-chip" style={{ height: 28 }} onClick={() => send({ type: 'agent.cancel', id: a.id })}>CANCEL</button>
    </div>
  );
}

/** One thin bar for the whole run: five segments, the live one in the accent. */
function MiniRail({ a, height = 4 }: { a: AgentInfo; height?: number }) {
  const at = AGENT_PHASES.indexOf(a.phase);
  return (
    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(5, 1fr)', gap: 3 }}>
      {AGENT_PHASES.map((p, i) => {
        const done = a.status === 'done' || (a.status !== 'awaiting' && a.status !== 'queued' && i < at);
        const now = (a.status === 'running' || a.status === 'failed') && i === at;
        return <b key={p} style={{ display: 'block', height, background: now ? 'var(--accent)' : done ? 'var(--ink)' : 'var(--track)' }} className={now && a.status === 'running' ? 'bl' : undefined} />;
      })}
    </div>
  );
}

function Orbit({ agents, doneToday, now }: { agents: AgentInfo[]; doneToday: number; now: number }) {
  return (
    <>
      <Header agents={agents} />
      <Wiring agents={agents} />
      <RingTags agents={agents} />
      <div style={{ pointerEvents: 'auto' }}>
        {agents.map((a, i) => <AgentCard key={a.id} a={a} slot={SLOTS[i]} i={i} now={now} />)}
      </div>
      <Stats agents={agents} doneToday={doneToday} />
    </>
  );
}

function Lanes({ agents, doneToday, now }: { agents: AgentInfo[]; doneToday: number; now: number }) {
  const W = 1344, LEFT = 48, NAME = 250, FACTS = 330, RAIL = W - NAME - FACTS - 48;
  return (
    <>
      <Header agents={agents} extra="TIMELINE" />
      <div style={{ position: 'absolute', left: LEFT + NAME + 24, top: 92, width: RAIL, display: 'grid', gridTemplateColumns: 'repeat(5, 1fr)' }}>
        {AGENT_PHASES.map((p) => (
          <span key={p} style={{ fontSize: 10, letterSpacing: '0.14em', color: 'var(--ink-label)', borderLeft: '1px solid var(--line-soft)', paddingLeft: 8 }}>{p.toUpperCase()}</span>
        ))}
      </div>
      {agents.map((a, i) => {
        const p = progress(a);
        const secs = a.status === 'running' && a.started ? now - a.started : a.seconds;
        const top = 116 + i * 78;
        return (
          <section key={a.id} className="jv-card card" style={{ position: 'absolute', left: LEFT, top, width: W, height: 68, flexDirection: 'row', alignItems: 'center', gap: 24, padding: '0 16px', animationDelay: `${0.08 * i}s`, borderColor: a.status === 'awaiting' ? 'var(--accent)' : undefined }}>
            <div style={{ width: NAME - 16, display: 'flex', flexDirection: 'column', gap: 2 }}>
              <span style={{ fontSize: 10, letterSpacing: '0.12em', color: 'var(--ink-label)' }}><span style={{ color: HOT(a) ? 'var(--accent)' : 'var(--ink)' }}>{a.id}</span> // {a.repo}</span>
              <span className="jv-title" style={{ fontSize: 22, lineHeight: '24px', ...ELL }}>{a.title}</span>
            </div>
            <div style={{ width: RAIL, position: 'relative', display: 'flex', flexDirection: 'column', gap: 6 }}>
              {a.status === 'awaiting' ? (
                <div style={{ display: 'flex', alignItems: 'center', gap: 16 }}>
                  <span className="jv-body" style={{ flex: 1, ...ELL }}>{a.brief}</span>
                  <Approve a={a} />
                </div>
              ) : (
                <>
                  <div style={{ position: 'relative', height: 10 }}>
                    <div className="jv-progress" style={{ position: 'absolute', inset: 0 }}>
                      <i className="bx" style={{ width: `${(p * 100).toFixed(1)}%`, ...(HOT(a) ? { background: 'repeating-linear-gradient(90deg, var(--accent) 0px, var(--accent) 6px, transparent 6px, transparent 9px)' } : {}) }} />
                    </div>
                    {a.status === 'running' && <i className="bl" style={{ position: 'absolute', top: -4, left: `calc(${(p * 100).toFixed(1)}% - 1px)`, width: 2, height: 18, background: 'var(--accent)' }} />}
                  </div>
                  <span style={{ fontSize: 11, lineHeight: '14px', color: a.status === 'running' ? 'var(--ink)' : 'var(--ink-label)', ...ELL }}>
                    {a.status === 'running' ? <><span style={{ color: 'var(--accent)' }}>›</span> {a.action}</> : a.status === 'queued' ? 'Waiting for a free slot' : a.result}
                  </span>
                </>
              )}
            </div>
            <div style={{ width: FACTS - 16, display: 'grid', gridTemplateColumns: '0.6fr 1.2fr 0.9fr 0.9fr 1.2fr', gap: 8, alignItems: 'center' }}>
              <Fact k="FILES" v={a.files} />
              <Fact k="LINES" v={<>+{a.added} <span style={{ color: 'var(--ink-label)' }}>−{a.removed}</span></>} />
              <Fact k="TESTS" v={a.tests ? `${a.tests.passed}/${a.tests.total}` : '—'} />
              <Fact k={a.pr ? 'PR' : 'TIME'} v={a.pr ? `#${a.pr}` : clock(secs)} />
              <div style={{ justifySelf: 'end' }}><Badge a={a} /></div>
            </div>
          </section>
        );
      })}
      <Stats agents={agents} doneToday={doneToday} style={{ left: 48, top: 640, width: 900, justifyContent: 'flex-start', gap: 56 }} size={56} />
    </>
  );
}

const POD_W = 232, POD_H = 116;
function Satellites({ agents, doneToday, now }: { agents: AgentInfo[]; doneToday: number; now: number }) {
  const n = Math.max(agents.length, 1);
  const RX = 520, RY = 290;
  const pods = agents.map((a, i) => {
    const deg = -90 + (360 / n) * i + (n % 2 ? 0 : 180 / n);
    const r = (deg * Math.PI) / 180;
    const cx = CX + RX * Math.cos(r), cy = CY + 20 + RY * Math.sin(r);
    return { a, i, deg, x: Math.min(1392 - POD_W, Math.max(48, cx - POD_W / 2)), y: Math.min(800 - POD_H, Math.max(96, cy - POD_H / 2)), cx, cy };
  });
  return (
    <>
      <Header agents={agents} extra="SATELLITES" />
      <svg width={1440} height={900} aria-hidden="true" style={{ position: 'absolute', inset: 0, pointerEvents: 'none' }}>
        <g style={{ transformOrigin: `${CX}px ${CY}px`, animation: 'spin 120s linear infinite' }}>
          <ellipse cx={CX} cy={CY + 20} rx={RX} ry={RY} fill="none" stroke="var(--line-control)" strokeDasharray="1 9" />
        </g>
        <circle cx={CX} cy={CY} r={RING - 6} fill="none" stroke="var(--line-soft)" />
        {pods.map(({ a, i, deg }) => {
          const ring = pt(deg, RING - 6);
          const end = { x: pods[i].cx, y: pods[i].cy };
          const hot = HOT(a);
          return (
            <g key={a.id}>
              <path className="dr" pathLength={680} d={`M${ring.x.toFixed(1)} ${ring.y.toFixed(1)} L${end.x.toFixed(1)} ${end.y.toFixed(1)}`} stroke={hot ? 'var(--accent)' : 'var(--frame)'} strokeWidth={1} style={{ animationDelay: `${0.1 * i + 0.3}s` }} />
              <path d={arcPath(deg, 360 / n - 6, RING - 6)} pathLength={100} fill="none" stroke={hot ? 'var(--accent)' : 'var(--ink)'} strokeWidth={4} strokeDasharray={`${(progress(a) * 100).toFixed(1)} 100`} style={{ transition: 'stroke-dasharray .6s cubic-bezier(.16,1,.3,1)' }} />
              <circle className={a.status === 'running' ? 'bl' : undefined} cx={ring.x} cy={ring.y} r={4} fill={hot ? 'var(--accent)' : 'var(--ink)'} />
            </g>
          );
        })}
      </svg>
      {pods.map(({ a, i, x, y }) => {
        const secs = a.status === 'running' && a.started ? now - a.started : a.seconds;
        return (
          <section key={a.id} className="jv-card card" style={{ position: 'absolute', left: x, top: y, width: POD_W, height: POD_H, gap: 6, padding: '10px 12px', animationDelay: `${0.1 * i}s`, borderColor: a.status === 'awaiting' ? 'var(--accent)' : undefined, overflow: 'hidden' }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <span style={{ fontSize: 10, letterSpacing: '0.12em', color: HOT(a) ? 'var(--accent)' : 'var(--ink-label)' }}>{a.id}</span>
              <Badge a={a} />
            </div>
            <span className="jv-title" style={{ fontSize: 20, lineHeight: '20px', ...ELL }}>{a.title}</span>
            <MiniRail a={a} />
            {a.status === 'awaiting' ? <Approve a={a} /> : (
              <span style={{ fontSize: 11, lineHeight: '15px', color: 'var(--ink-label)', ...ELL }}>
                {a.status === 'running' ? a.action : a.status === 'queued' ? 'Queued' : a.pr ? `PR #${a.pr} // ${a.files} FILES` : a.result}
                {a.status === 'running' && <span style={{ float: 'right', color: 'var(--ink)' }}>{clock(secs)}</span>}
              </span>
            )}
          </section>
        );
      })}
      <Stats agents={agents} doneToday={doneToday} style={{ left: 470, width: 500, top: 770 }} size={30} />
    </>
  );
}

function Deck({ agents, doneToday, now }: { agents: AgentInfo[]; doneToday: number; now: number }) {
  const [pick, setPick] = useState('');
  const focus = agents.find((a) => a.id === pick) || agents.find((a) => a.status === 'running') || agents[0];
  return (
    <>
      <Header agents={agents} extra="COMMAND DECK" />
      <div style={{ position: 'absolute', left: 48, top: 96, width: 340, display: 'flex', flexDirection: 'column', gap: 8, pointerEvents: 'auto' }}>
        {agents.map((a, i) => {
          const on = focus?.id === a.id;
          return (
            <button key={a.id} className="jv-card card" onClick={() => setPick(a.id)} aria-pressed={on}
              style={{ textAlign: 'left', color: 'var(--ink)', font: 'inherit', gap: 6, padding: '10px 14px', animationDelay: `${0.08 * i}s`, borderColor: on ? 'var(--accent)' : a.status === 'awaiting' ? 'var(--accent)' : undefined }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
                <span style={{ fontSize: 10, letterSpacing: '0.12em', color: 'var(--ink-label)', ...ELL }}><span style={{ color: HOT(a) ? 'var(--accent)' : 'var(--ink)' }}>{a.id}</span> {a.title}</span>
                <Badge a={a} />
              </div>
              <MiniRail a={a} height={3} />
            </button>
          );
        })}
      </div>
      {focus && (
        <section key={focus.id} className="jv-card card" style={{ position: 'absolute', left: 1032, top: 96, width: 360, height: 704, gap: 12, overflow: 'hidden', borderColor: focus.status === 'awaiting' ? 'var(--accent)' : undefined }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            <span className="jv-card__head" style={{ padding: 0 }}><span style={{ color: 'var(--ink)' }}>{focus.id}</span> // {focus.repo}</span>
            <Badge a={focus} />
          </div>
          <div className="jv-title" style={{ fontSize: 30, lineHeight: '30px' }}>{focus.title}</div>
          <div className="jv-body">{focus.brief}</div>
          {focus.status === 'awaiting' ? <Approve a={focus} /> : <Phases a={focus} />}
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(4, 1fr)', gap: 8, borderTop: '1px solid var(--line-soft)', borderBottom: '1px solid var(--line-soft)', padding: '8px 0' }}>
            <Fact k="FILES" v={focus.files} />
            <Fact k="LINES" v={<>+{focus.added} <span style={{ color: 'var(--ink-label)' }}>−{focus.removed}</span></>} />
            <Fact k="TESTS" v={focus.tests ? `${focus.tests.passed}/${focus.tests.total}` : '—'} />
            <Fact k={focus.pr ? 'PR' : 'TIME'} v={focus.pr ? `#${focus.pr}` : clock(focus.status === 'running' && focus.started ? now - focus.started : focus.seconds)} />
          </div>
          <span style={{ fontSize: 11, fontWeight: 600, letterSpacing: '0.1em', color: 'var(--ink-label)' }}>LOG // CLAUDE CODE</span>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 4, flex: 1, overflow: 'hidden', justifyContent: 'flex-end' }}>
            {focus.steps.slice(-12).map((s, i, all) => (
              <div key={s.t + s.tool + i} className={i === all.length - 1 ? 'in' : undefined} style={{ display: 'flex', gap: 10, fontSize: 11, lineHeight: '16px', color: i === all.length - 1 ? 'var(--ink)' : 'var(--ink-label)' }}>
                <span style={{ color: 'var(--ink-muted)', fontVariantNumeric: 'tabular-nums' }}>{clock(s.t - (focus.started || s.t))}</span>
                <span style={{ width: 42, flex: 'none', color: i === all.length - 1 ? 'var(--accent)' : undefined }}>{s.tool}</span>
                <span style={ELL}>{s.detail}</span>
              </div>
            ))}
            {focus.result && focus.status !== 'running' && <div className="jv-body" style={{ marginTop: 8 }}>{focus.result}</div>}
          </div>
        </section>
      )}
      <Stats agents={agents} doneToday={doneToday} style={{ left: 48, top: 96 + agents.length * 58 + 24, width: 340, flexWrap: 'wrap', justifyContent: 'flex-start', columnGap: 32, rowGap: 16 }} size={36} />
    </>
  );
}

const LAYOUTS: { id: AgentsLayout; name: string }[] = [
  { id: 'orbit', name: 'ORBIT' }, { id: 'lanes', name: 'LANES' }, { id: 'satellites', name: 'SATELLITES' }, { id: 'deck', name: 'DECK' },
];

/** Layout picker: in the app it saves the HUD setting, in the preview it only switches. */
function LayoutSwitch({ layout }: { layout: AgentsLayout }) {
  const hud = useHud((s) => s.settings.hud) || {};
  const back = useContext(BoardBack);
  const pick = (id: AgentsLayout) => {
    if (DEMO) { useHud.setState({ agentsLayout: id }); try { history.replaceState(null, '', '#' + id); } catch { /* sandboxed */ } return; }
    send({ type: 'settings.update', patch: { hud: { ...hud, agents_layout: id } } });
  };
  return (
    <div style={{ position: 'absolute', left: 48, top: 66, display: 'flex', gap: 6, pointerEvents: 'auto', zIndex: 5 }}>
      {back && <button className="jv-chip" onClick={back} style={{ height: 22, fontSize: 10, padding: '0 8px', marginRight: 10 }}>‹ CREW</button>}
      {LAYOUTS.map((l) => (
        <button key={l.id} className="jv-chip" aria-pressed={layout === l.id} style={{ height: 22, fontSize: 10, padding: '0 8px' }}
          onClick={() => pick(l.id)}>
          {l.name}
        </button>
      ))}
    </div>
  );
}

const DEMO = typeof location !== 'undefined' && (new URLSearchParams(location.search).get('agents') === 'demo' || import.meta.env.VITE_AGENTS_DEMO === '1');

export function AgentsLayer() {
  const open = useHud((s) => s.agents.open && !s.crew.view);
  return open ? <AgentsBoard /> : null;
}

export function AgentsBoard() {
  const { items, doneToday } = useHud((s) => s.agents);
  const layout = useHud((s) => s.agentsLayout || s.settings.hud?.agents_layout || 'orbit') as AgentsLayout;
  const now = useNow();
  const agents = items.slice(0, SLOTS.length);
  const View = { orbit: Orbit, lanes: Lanes, satellites: Satellites, deck: Deck }[layout] || Orbit;
  return (
    <div key={layout} style={{ position: 'absolute', inset: 0, pointerEvents: 'none' }}>
      <View agents={agents} doneToday={doneToday} now={now} />
      <LayoutSwitch layout={layout} />
    </div>
  );
}
