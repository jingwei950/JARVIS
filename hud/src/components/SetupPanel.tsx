import { useEffect, useState } from 'react';
import type { ReactNode } from 'react';
import { send } from '../api/socket';
import { useHud } from '../store';
import { CloseIcon, head, iconBtn, panelBox } from './Panels';
import { EngineTab } from './EngineTab';

// SETUP: the things you set once, as the old window's gear drawer had them.
// Each section is a tab; more join as they are built.

export const small = { fontSize: 11, lineHeight: '16px', letterSpacing: '0.06em', color: 'var(--ink-label)' } as const;
export const rowBox = { display: 'flex', flexDirection: 'column' as const, gap: 6, padding: '12px 16px', borderBottom: '1px solid var(--line-soft)' };
export const mini = { height: 28, padding: '0 10px' } as const;

export type SetupTab = 'settings' | 'voice' | 'engine' | 'memory' | 'phone';
const TABS: { id: SetupTab; label: string; render: () => ReactNode }[] = [];
export function registerSetupTab(id: SetupTab, label: string, render: () => ReactNode) {
  if (!TABS.some((t) => t.id === id)) TABS.push({ id, label, render });
}

function MemoryTab() {
  const { items, shared, vault, note, ready } = useHud((s) => s.memory);
  const [filter, setFilter] = useState('');
  useEffect(() => { send({ type: 'memory.refresh' }); }, []);
  const f = filter.trim().toLowerCase();
  const shown = f ? items.filter((m) => `${m.category} ${m.key} ${m.value}`.toLowerCase().includes(f)) : items;
  return (
    <>
      <div style={rowBox}>
        <span style={small}>
          {items.length} STORED FACTS, NEWEST FIRST. {vault ? `KEPT AS NOTES IN YOUR OBSIDIAN VAULT, WHERE YOU CAN EDIT THEM: ${shared.toUpperCase()}.` : shared ? `SHARED WITH YOUR OTHER COMPUTERS THROUGH ${shared.toUpperCase()}.` : 'KEPT ONLY ON THIS COMPUTER (MEMORY/LONG_TERM.JSON).'}
        </span>
        <input className="jv-input" value={filter} placeholder="Search what JARVIS remembers" onChange={(e) => setFilter(e.target.value)} aria-label="Search memory" />
        {note && <span style={{ ...small, color: 'var(--ink)' }}>{note}</span>}
      </div>
      {!ready && <div style={rowBox}><span style={small}>Loading…</span></div>}
      {ready && shown.length === 0 && <div style={rowBox}><span style={small}>{items.length ? 'Nothing matches.' : 'Nothing stored yet.'}</span></div>}
      {shown.map((m) => (
        <div key={`${m.category}/${m.key}`} style={{ ...rowBox, flexDirection: 'row', alignItems: 'flex-start', gap: 12 }}>
          <div style={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column', gap: 3 }}>
            <span style={small}>{m.category.toUpperCase()} · {m.key.replace(/_/g, ' ').toUpperCase()}{m.updated ? ` · ${m.updated}` : ''}</span>
            <span style={{ fontSize: 13, lineHeight: '20px', overflowWrap: 'anywhere' }}>{m.value}</span>
          </div>
          <button type="button" className="jv-chip" style={{ ...mini, flex: 'none' }} aria-label={`Forget ${m.key}`}
            onClick={() => send({ type: 'memory.forget', category: m.category, key: m.key })}>FORGET</button>
        </div>
      ))}
    </>
  );
}
function Switch({ name, hint, on, onChange, disabled }: { name: string; hint: string; on: boolean; onChange: (v: boolean) => void; disabled?: boolean }) {
  return (
    <div style={{ ...rowBox, flexDirection: 'row', alignItems: 'center', gap: 12 }}>
      <div style={{ flex: 1, display: 'flex', flexDirection: 'column', gap: 3 }}>
        <span style={{ fontSize: 13, lineHeight: '20px' }}>{name}</span>
        <span style={small}>{hint}</span>
      </div>
      <button type="button" className="jv-chip" role="switch" aria-checked={on} aria-label={`${name}: ${on ? 'on' : 'off'}`} disabled={disabled}
        onClick={() => onChange(!on)} style={{ ...mini, flex: 'none', minWidth: 52, borderColor: on ? 'var(--accent)' : undefined, color: on ? 'var(--ink)' : 'var(--ink-label)' }}>
        {on ? 'ON' : 'OFF'}
      </button>
    </div>
  );
}

function SettingsTab() {
  const p = useHud((s) => s.prefs);
  useEffect(() => { send({ type: 'prefs.refresh' }); }, []);
  const set = (key: string, value: boolean) => send({ type: 'pref.set', key, value });
  if (!p) return <div style={rowBox}><span style={small}>Settings appear once JARVIS is connected.</span></div>;
  const w = p.wake || { ready: false, enabled: false, awake: true };
  return (
    <>
      {p.note && <div style={rowBox}><span style={{ ...small, color: 'var(--ink)' }}>{p.note}</span></div>}
      <Switch name="Wake word" on={w.enabled} onChange={(v) => set('wake', v)}
        hint={w.ready ? 'Sleeps until you say “Jarvis”.' : 'Turning it on downloads the wake word model once.'} />
      {w.enabled && (
        <Switch name="Awake now" on={w.awake} onChange={(v) => set('awake', v)} hint={w.awake ? 'Listening. Turn off to put JARVIS to sleep.' : 'Asleep until the wake word.'} />
      )}
      <Switch name="Push-to-talk" on={!!p.ptt} onChange={(v) => set('ptt', v)}
        hint={p.ptt ? `The mic opens only while you hold ${p.ptt_key || 'the key'}.` : 'Hold a key to talk instead of an open mic.'} />
      <Switch name="Morning brief" on={!!p.brief} onChange={(v) => set('brief', v)} hint="News and weather when JARVIS starts." />
      <Switch name="Proactive audio" on={!!p.proactive} onChange={(v) => set('proactive', v)} hint="Lets JARVIS ignore talk that isn’t for it. Applies on the next connection." />
      <Switch name="Start at login" on={!!p.autostart} onChange={(v) => set('autostart', v)} hint="Opens JARVIS when you log in to this computer." />
      <div style={{ ...rowBox, flexDirection: 'row', alignItems: 'center', gap: 12 }}>
        <div style={{ flex: 1, display: 'flex', flexDirection: 'column', gap: 3 }}>
          <span style={{ fontSize: 13, lineHeight: '20px' }}>Full screen</span>
          <span style={small}>{p.window ? 'Fill the screen with the HUD.' : 'Needs the JARVIS window, not a browser tab.'}</span>
        </div>
        <button type="button" className="jv-chip" style={{ ...mini, flex: 'none' }} disabled={!p.window} onClick={() => set('fullscreen', true)}>TOGGLE</button>
      </div>
    </>
  );
}
registerSetupTab('settings', 'SETTINGS', () => <SettingsTab />);
function Field({ label, children }: { label: string; children: ReactNode }) {
  return <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}><span style={small}>{label}</span>{children}</label>;
}

function VoiceTab() {
  const v = useHud((s) => s.voice);
  const [form, setForm] = useState({ assistant_name: '', user_name: '', voice: '', language: '', input: '', output: '' });
  const [vol, setVol] = useState<number | null>(null);
  useEffect(() => { send({ type: 'voice.refresh', refresh: true }); }, []);
  useEffect(() => { setVol(v?.volume ?? null); }, [v?.volume]);
  useEffect(() => { if (v) setForm({ assistant_name: v.assistant_name, user_name: v.user_name, voice: v.voice, language: v.language ?? '', input: v.input, output: v.output }); }, [v?.assistant_name, v?.user_name, v?.voice, v?.language, v?.input, v?.output]);
  if (!v) return <div style={rowBox}><span style={small}>Loading…</span></div>;
  const set = (k: keyof typeof form, val: string) => setForm((f) => ({ ...f, [k]: val }));
  const select = (k: 'input' | 'output', list: string[]) => (
    <select className="jv-input" value={form[k]} onChange={(e) => set(k, e.target.value)}>
      <option value="">System default</option>
      {list.map((d) => <option key={d} value={d}>{d}</option>)}
    </select>
  );
  return (
    <form onSubmit={(e) => { e.preventDefault(); send({ type: 'voice.set', ...form }); }} style={{ display: 'flex', flexDirection: 'column' }}>
      <div style={{ ...rowBox, gap: 10 }}>
        <Field label="ASSISTANT NAME"><input className="jv-input" value={form.assistant_name} onChange={(e) => set('assistant_name', e.target.value)} /></Field>
        <Field label="WHAT IT CALLS YOU"><input className="jv-input" value={form.user_name} placeholder="sir" onChange={(e) => set('user_name', e.target.value)} /></Field>
      </div>
      <div style={{ ...rowBox, gap: 8 }}>
        <span style={small}>VOICE</span>
        <div role="radiogroup" aria-label="Voice" style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
          {v.voices.map((name) => (
            <button key={name} type="button" role="radio" aria-checked={form.voice === name} className="jv-chip" onClick={() => set('voice', name)}
              style={{ ...mini, borderColor: form.voice === name ? 'var(--accent)' : undefined }}>{name.toUpperCase()}</button>
          ))}
        </div>
      </div>
      {v.languages && v.languages.length > 0 && (
        <div style={{ ...rowBox, gap: 8 }}>
          <span style={small}>LANGUAGE</span>
          <div role="radiogroup" aria-label="Language" style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
            {v.languages.map((l) => (
              <button key={l.id} type="button" role="radio" aria-checked={form.language === l.id} className="jv-chip" onClick={() => set('language', l.id)}
                style={{ ...mini, borderColor: form.language === l.id ? 'var(--accent)' : undefined }}>{l.label.toUpperCase()}</button>
            ))}
          </div>
          <span style={small}>JARVIS only ever replies in these. Saving reconnects the voice.</span>
        </div>
      )}
      <div style={{ ...rowBox, gap: 10 }}>
        <Field label="MICROPHONE">{select('input', v.inputs)}</Field>
        <div><button type="button" className="jv-chip" style={mini} onClick={() => send({ type: 'voice.test', what: 'input', device: form.input })}>TEST MICROPHONE</button></div>
        <Field label="SPEAKER">{select('output', v.outputs)}</Field>
        {vol !== null && (
          <Field label={`OUTPUT VOLUME · ${vol}%`}>
            <input type="range" min={0} max={100} value={vol} aria-label="Output volume"
              onChange={(e) => setVol(Number(e.target.value))}
              onPointerUp={() => send({ type: 'voice.volume', value: vol, device: form.output })}
              onKeyUp={() => send({ type: 'voice.volume', value: vol, device: form.output })} />
          </Field>
        )}
        <div><button type="button" className="jv-chip" style={mini} onClick={() => send({ type: 'voice.test', what: 'output', device: form.output })}>TEST SOUND</button></div>
        {v.test && <span style={{ fontSize: 12, lineHeight: '18px', color: v.test.ok ? 'var(--ink)' : 'var(--accent)' }}>{v.test.what === 'input' ? 'MICROPHONE: ' : 'SPEAKER: '}{v.test.verdict}</span>}
      </div>
      <div style={{ display: 'flex', alignItems: 'center', gap: 12, padding: '12px 16px 14px' }}>
        <button type="submit" className="jv-chip" style={{ ...mini, borderColor: 'var(--accent)' }}>SAVE</button>
        {v.note && <span style={small}>{v.note}</span>}
      </div>
    </form>
  );
}
registerSetupTab('voice', 'VOICE & AUDIO', () => <VoiceTab />);
registerSetupTab('engine', 'ENGINE', () => <EngineTab />);
registerSetupTab('memory', 'MEMORY', () => <MemoryTab />);

function PhoneTab() {
  const ph = useHud((s) => s.phone);
  const [now, setNow] = useState(Date.now() / 1000);
  useEffect(() => { const id = window.setInterval(() => setNow(Date.now() / 1000), 1000); return () => clearInterval(id); }, []);
  const left = ph?.expires ? Math.max(0, Math.round(ph.expires - now)) : 0;
  const svg = (ph?.qr || '').replace(/^<\?xml[^>]*>\s*/, '');
  return (
    <div style={{ display: 'flex', flexDirection: 'column' }}>
      <div style={rowBox}>
        <span style={{ fontSize: 13, lineHeight: '20px' }}>Use JARVIS from your phone</span>
        <span style={small}>Scan the code with your phone’s camera while it’s on the same network (or Tailscale). The key works once and expires in 10 minutes.</span>
      </div>
      {ph?.ready && (
        <div style={{ ...rowBox, alignItems: 'center', gap: 10 }}>
          {svg
            ? <div aria-label="Pairing QR code" role="img" style={{ width: 220, height: 220, padding: 10, background: '#fff' }} dangerouslySetInnerHTML={{ __html: svg.replace('<svg ', '<svg width="200" height="200" ') }} />
            : <span style={small}>Install qrcode to show a code; use the address and key below instead.</span>}
          <span style={{ fontSize: 13, lineHeight: '20px', overflowWrap: 'anywhere', textAlign: 'center' }}>{ph.url}</span>
          <span style={{ ...small, color: 'var(--ink)', fontSize: 16, letterSpacing: '0.2em' }}>KEY {ph.key}</span>
          <span style={{ ...small, color: ph.connected ? '#5fe0a0' : 'var(--ink-label)' }}>
            {ph.connected ? 'PHONE CONNECTED' : left ? `EXPIRES IN ${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')}` : 'EXPIRED: MAKE A NEW KEY'}
          </span>
        </div>
      )}
      {ph?.note && <div style={rowBox}><span style={{ ...small, color: ph.ready ? 'var(--ink-label)' : 'var(--accent)' }}>{ph.note}</span></div>}
      <div style={{ padding: '12px 16px 14px' }}>
        <button type="button" className="jv-chip" style={{ ...mini, borderColor: 'var(--accent)' }} onClick={() => send({ type: 'phone.pair' })}>{ph?.ready ? 'NEW KEY' : 'SHOW PAIRING CODE'}</button>
      </div>
    </div>
  );
}
registerSetupTab('phone', 'PHONE', () => <PhoneTab />);

export function SetupPanel() {
  const setPanel = useHud((s) => s.setPanel);
  const [tab, setTab] = useState<SetupTab>(TABS[0].id);
  const cur = TABS.find((t) => t.id === tab) || TABS[0];
  return (
    <div className="in" role="dialog" aria-label="Setup" style={{ ...panelBox, width: 460, maxHeight: 680, display: 'flex', flexDirection: 'column', overflow: 'hidden' }}>
      <div style={head}>
        <span>SETUP // {cur.label}</span>
        <button type="button" onClick={() => setPanel(null)} aria-label="Close" style={iconBtn}><CloseIcon /></button>
      </div>
      <div role="tablist" style={{ display: 'flex', flexWrap: 'wrap', gap: 8, padding: '10px 16px', borderBottom: '1px solid var(--line-soft)' }}>
        {TABS.map((t) => (
          <button key={t.id} type="button" role="tab" aria-selected={tab === t.id} className="jv-chip" onClick={() => setTab(t.id)}
            style={{ ...mini, borderColor: tab === t.id ? 'var(--accent)' : undefined }}>{t.label}</button>
        ))}
      </div>
      <div style={{ flex: 1, minHeight: 0, overflowY: 'auto' }}>{cur.render()}</div>
    </div>
  );
}
