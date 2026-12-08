import { useEffect, useState } from 'react';
import { send } from '../api/socket';
import type { PluginInfo, RoutineInfo, TaskItem } from '../api/types';
import { useHud } from '../store';
import { CloseIcon, head, iconBtn, panelBox } from './Panels';

// The ROUTINES and PLUGINS panels: drop-downs under the chips, built from the Panel
// component (header with //, close button, body) with Chip toggles and the line inputs.

const label = { fontSize: 11, lineHeight: '16px', fontWeight: 600, letterSpacing: '0.1em', color: 'var(--ink-label)' } as const;
const small = { fontSize: 11, lineHeight: '16px', letterSpacing: '0.06em', color: 'var(--ink-label)' } as const;
const row = { display: 'flex', flexDirection: 'column' as const, gap: 6, padding: '12px 16px', borderBottom: '1px solid var(--line-soft)' };
const mini = { height: 28, padding: '0 10px' } as const;

function Toggle({ on, onChange, name }: { on: boolean; onChange: (v: boolean) => void; name: string }) {
  return (
    <button type="button" className="jv-chip" role="switch" aria-checked={on} aria-label={`${name}: ${on ? 'on' : 'off'}`}
      onClick={() => onChange(!on)}
      style={{ ...mini, flex: 'none', minWidth: 52, borderColor: on ? 'var(--accent)' : undefined, color: on ? 'var(--ink)' : 'var(--ink-label)' }}>
      {on ? 'ON' : 'OFF'}
    </button>
  );
}

function Shell({ title, onClose, children, foot }: { title: string; onClose: () => void; children: React.ReactNode; foot?: React.ReactNode }) {
  return (
    <div className="in" role="dialog" aria-label={title} style={{ ...panelBox, width: 420, maxHeight: 640, display: 'flex', flexDirection: 'column', overflow: 'hidden' }}>
      <div style={head}>
        <span>{title}</span>
        <button type="button" onClick={onClose} aria-label="Close" style={iconBtn}><CloseIcon /></button>
      </div>
      <div style={{ flex: 1, minHeight: 0, overflowY: 'auto' }}>{children}</div>
      {foot}
    </div>
  );
}

const ago = (ts: number) => {
  if (!ts) return 'never run';
  const d = new Date(ts * 1000);
  return `last ${d.toLocaleDateString([], { day: '2-digit', month: 'short' })} ${d.toTimeString().slice(0, 5)}`;
};

function RoutineRow({ r }: { r: RoutineInfo }) {
  return (
    <div style={row}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
        <span style={{ flex: 1, fontSize: 13, lineHeight: '20px' }}>{r.name}</span>
        <Toggle on={r.enabled} name={r.name} onChange={(v) => send({ type: 'routine.toggle', id: r.id, enabled: v })} />
      </div>
      <span style={small}>{r.when.toUpperCase()} · {ago(r.last_run).toUpperCase()}</span>
      {r.text && <span style={{ fontSize: 12, lineHeight: '18px', color: 'var(--ink-label)' }}>{r.text}</span>}
      <div style={{ display: 'flex', gap: 8, marginTop: 2 }}>
        <button type="button" className="jv-chip" style={mini} onClick={() => send({ type: 'routine.run', id: r.id })}>RUN NOW</button>
        {!r.system && (
          <button type="button" className="jv-chip" style={mini} onClick={() => send({ type: 'routine.remove', id: r.id })}>DELETE</button>
        )}
      </div>
    </div>
  );
}

const STATUS: Record<string, string> = { running: 'RUNNING', waiting_quota: 'WAITING', queued: 'QUEUED', scheduled: 'SCHEDULED', done: 'DONE', failed: 'FAILED', cancelled: 'CANCELLED' };

function TaskRow({ t, open }: { t: TaskItem; open: boolean }) {
  return (
    <div style={row}>
      <button type="button" onClick={() => send({ type: 'task.open', id: open ? '' : t.id })} aria-expanded={open}
        style={{ all: 'unset', cursor: 'pointer', display: 'flex', flexDirection: 'column', gap: 4 }}>
        <span style={{ fontSize: 13, lineHeight: '20px' }}>{t.title}</span>
        <span style={{ ...small, color: t.status === 'failed' ? 'var(--accent)' : t.active ? 'var(--ink)' : 'var(--ink-label)' }}>
          {STATUS[t.status] || t.status.toUpperCase()} · {t.agent.toUpperCase()} · {t.minutes}/{t.budget} MIN · {t.rounds} ROUNDS
        </span>
      </button>
      {open && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 6, paddingTop: 4 }}>
          {t.error && <span style={{ fontSize: 12, lineHeight: '18px', color: 'var(--accent)' }}>{t.error}</span>}
          {t.result
            ? <span style={{ fontSize: 12, lineHeight: '18px', color: 'var(--ink-body)', whiteSpace: 'pre-wrap' }}>{t.result}</span>
            : (t.events || []).map((e, i) => <span key={i} style={{ fontSize: 12, lineHeight: '18px', color: 'var(--ink-label)' }}>· {e}</span>)}
          {t.report && <span style={small}>FULL REPORT: {t.report}</span>}
        </div>
      )}
      {t.active && (
        <div><button type="button" className="jv-chip" style={mini} onClick={() => send({ type: 'task.cancel', id: t.id })}>CANCEL</button></div>
      )}
    </div>
  );
}

function Tabs({ tab, setTab }: { tab: 'routines' | 'tasks'; setTab: (t: 'routines' | 'tasks') => void }) {
  const tasks = useHud((s) => s.tasks.items.filter((t) => t.active).length);
  const b = (id: 'routines' | 'tasks', text: string) => (
    <button type="button" role="tab" aria-selected={tab === id} onClick={() => setTab(id)} className="jv-chip"
      style={{ ...mini, borderColor: tab === id ? 'var(--accent)' : undefined }}>{text}</button>
  );
  return <div role="tablist" style={{ display: 'flex', gap: 8, padding: '10px 16px', borderBottom: '1px solid var(--line-soft)' }}>{b('routines', 'ROUTINES')}{b('tasks', tasks ? `TASKS · ${tasks} ACTIVE` : 'TASKS')}</div>;
}

export function RoutinesPanel() {
  const { ready, items, quiet, note } = useHud((s) => s.routines);
  const tasks = useHud((s) => s.tasks);
  const setPanel = useHud((s) => s.setPanel);
  const [between, setBetween] = useState('');
  const [tab, setTab] = useState<'routines' | 'tasks'>('routines');
  useEffect(() => { send({ type: 'routines.refresh' }); send({ type: 'tasks.refresh' }); }, []);
  useEffect(() => { setBetween(quiet && quiet !== 'off' ? quiet : ''); }, [quiet]);
  // Background tasks move on their own; keep the list fresh while it's showing.
  useEffect(() => {
    if (tab !== 'tasks') return;
    const id = window.setInterval(() => send(useHud.getState().tasks.open ? { type: 'task.open', id: useHud.getState().tasks.open } : { type: 'tasks.refresh' }), 3000);
    return () => clearInterval(id);
  }, [tab]);

  return (
    <Shell title={tab === 'tasks' ? 'TASKS // BACKGROUND' : 'ROUTINES // SCHEDULE'} onClose={() => setPanel(null)}
      foot={tab === 'routines' ? (
        <form style={{ flex: 'none', display: 'flex', alignItems: 'flex-end', gap: 12, padding: '10px 16px 14px', borderTop: '1px solid var(--line-soft)' }}
          onSubmit={(e) => { e.preventDefault(); send({ type: 'routines.quiet', between: between.trim() || 'off' }); }}>
          <label style={{ flex: 1, display: 'flex', flexDirection: 'column', gap: 2 }}>
            <span style={label}>QUIET HOURS</span>
            <input className="jv-input" value={between} placeholder="off, or 23:00-07:00" onChange={(e) => setBetween(e.target.value)} />
          </label>
          <button type="submit" className="jv-chip" style={mini}>SET</button>
        </form>
      ) : undefined}>
      <Tabs tab={tab} setTab={setTab} />
      {tab === 'routines' ? (
        <>
          {!ready && <div style={{ ...row, borderBottom: 0 }}><span style={small}>Routines start once JARVIS is connected.</span></div>}
          {ready && items.length === 0 && <div style={row}><span style={small}>No routines yet.</span></div>}
          {items.map((r) => <RoutineRow key={r.id} r={r} />)}
          {note && <div style={{ padding: '10px 16px', fontSize: 12, lineHeight: '18px', color: 'var(--ink-label)' }}>{note}</div>}
          <div style={{ padding: '10px 16px 12px', ...small }}>To add one, ask JARVIS: "remind me every weekday at 8:30 to…"</div>
        </>
      ) : (
        <>
          {!tasks.ready && <div style={row}><span style={small}>Background tasks start once JARVIS is connected.</span></div>}
          {tasks.ready && tasks.items.length === 0 && <div style={row}><span style={small}>No background tasks yet.</span></div>}
          {tasks.items.map((t) => <TaskRow key={t.id} t={t} open={tasks.open === t.id} />)}
          <div style={{ padding: '10px 16px 12px', ...small }}>To start one, ask JARVIS: "research the best VR headsets in the background"</div>
        </>
      )}
    </Shell>
  );
}

function PluginForm({ p }: { p: PluginInfo }) {
  const s = p.settings!;
  const [values, setValues] = useState<Record<string, string>>(() =>
    Object.fromEntries(s.fields.map((f) => [f.key, f.type === 'password' ? '' : String(f.value ?? '')])));
  const set = (k: string, v: string) => setValues((x) => ({ ...x, [k]: v }));
  return (
    <form style={{ display: 'flex', flexDirection: 'column', gap: 10, paddingTop: 4 }}
      onSubmit={(e) => { e.preventDefault(); send({ type: 'plugin.config', namespace: s.namespace, values }); }}>
      {s.fields.map((f) => (
        <label key={f.key} style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
          <span style={small}>{f.label.toUpperCase()}{f.type === 'password' && f.set ? ' · SAVED' : ''}</span>
          <input className="jv-input" type={f.type === 'password' ? 'password' : 'text'} autoComplete="off"
            placeholder={f.type === 'password' && f.set ? 'Leave empty to keep the saved one' : f.placeholder || ''}
            value={values[f.key] ?? ''} onChange={(e) => set(f.key, e.target.value)} />
        </label>
      ))}
      <div style={{ display: 'flex', gap: 8 }}>
        <button type="submit" className="jv-chip" style={mini}>SAVE</button>
        {s.action && (
          <button type="button" className="jv-chip" style={mini} onClick={() => send({ type: 'plugin.test', namespace: s.namespace, values })}>{s.action}</button>
        )}
      </div>
    </form>
  );
}

function PluginRow({ p }: { p: PluginInfo }) {
  const [open, setOpen] = useState(false);
  return (
    <div style={row}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
        <span style={{ flex: 1, fontSize: 13, lineHeight: '20px' }}>{p.title}</span>
        {p.settings && (
          <button type="button" className="jv-chip" aria-expanded={open} style={mini} onClick={() => setOpen(!open)}>SETTINGS</button>
        )}
        {p.valid && <Toggle on={p.enabled} name={p.title} onChange={(v) => send({ type: 'plugin.enable', id: p.id, enabled: v })} />}
      </div>
      <span style={{ fontSize: 12, lineHeight: '18px', color: 'var(--ink-label)', display: '-webkit-box', WebkitLineClamp: 2, WebkitBoxOrient: 'vertical', overflow: 'hidden' }}>
        {p.description}
      </span>
      {!p.valid && p.error && <span style={{ fontSize: 12, lineHeight: '18px', color: 'var(--accent)' }}>{p.error}</span>}
      {open && p.settings && <PluginForm p={p} />}
      {p.note && <span style={{ fontSize: 12, lineHeight: '18px', color: 'var(--ink)' }}>{p.note}</span>}
    </div>
  );
}

export function PluginsPanel() {
  const { ready, items } = useHud((s) => s.plugins);
  const setPanel = useHud((s) => s.setPanel);
  useEffect(() => { send({ type: 'plugins.refresh' }); }, []);
  return (
    <Shell title="PLUGINS // SETTINGS" onClose={() => setPanel(null)}
      foot={<span className="jv-credit" style={{ flex: 'none', padding: '8px 16px 10px', borderTop: '1px solid var(--line-soft)' }}>BUILT ON MARK-LVII BY FATIHMAKES</span>}>
      {!ready && <div style={row}><span style={small}>Plugins load once JARVIS is connected.</span></div>}
      {items.map((p) => <PluginRow key={p.id} p={p} />)}
    </Shell>
  );
}
