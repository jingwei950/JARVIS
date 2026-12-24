import { useEffect, useMemo, useState } from 'react';
import { send } from '../api/socket';
import type { ProviderField, Service } from '../api/types';
import { useHud } from '../store';
import { LocalEngines } from './LocalEngines';
import { mini, rowBox, small } from './SetupPanel';

// ENGINE: what holds the conversation. Gemini Live (needs a Gemini key), or your own stack:
// speech-to-text, a model and a voice, each from any service the providers folder knows —
// Ollama, LM Studio, OpenAI-compatible hosts, Whisper, Piper… Also the model for background
// jobs (reading documents and the screen) and for writing code.

type Slot = 'stt' | 'llm' | 'tts';
const SLOTS: [Slot, string, string][] = [
  ['stt', 'HEARS YOU', 'Speech to text'], ['llm', 'THINKS', 'The model that answers'], ['tts', 'SPEAKS', 'Text to speech'],
];

function FieldInput({ f, value, onChange, choices }: { f: ProviderField; value: string; onChange: (v: string) => void; choices?: string[] }) {
  const opts = choices && choices.length ? choices : f.choices;
  if (f.kind === 'bool') {
    return <button type="button" className="jv-chip" role="switch" aria-checked={value === '1' || value === 'true'} style={{ ...mini, width: 60 }}
      onClick={() => onChange(value === '1' || value === 'true' ? '' : '1')}>{value === '1' || value === 'true' ? 'ON' : 'OFF'}</button>;
  }
  if (f.labels?.length) {
    // A text box with suggestions hides every choice but the one already in it.
    return (
      <select className="jv-input" value={value} onChange={(e) => onChange(e.target.value)}>
        {!f.choices.includes(value) && <option value={value}>{value || 'Default'}</option>}
        {f.choices.map((c, i) => <option key={c} value={c}>{f.labels?.[i] || c}</option>)}
      </select>
    );
  }
  if (opts.length) {
    // Presets to pick from, and still free to type any other value.
    const id = `dl-${f.key}-${opts.length}`;
    return (
      <>
        <input className="jv-input" list={id} value={value} placeholder={f.hint || ''} onChange={(e) => onChange(e.target.value)} autoComplete="off" />
        <datalist id={id}>{opts.map((c) => <option key={c} value={c} />)}</datalist>
      </>
    );
  }
  return <input className="jv-input" type={f.kind === 'secret' ? 'password' : f.kind === 'number' ? 'number' : 'text'} value={value} autoComplete="off"
    placeholder={f.kind === 'secret' && f.set ? 'Saved. Leave empty to keep it' : f.hint || ''} onChange={(e) => onChange(e.target.value)} />;
}

function ServiceForm({ svc, values, setValue }: { svc: Service; values: Record<string, string>; setValue: (k: string, v: string) => void }) {
  const test = useHud((s) => s.engine?.test);
  const [more, setMore] = useState(false);
  const listed = test?.sid === svc.sid ? test.items : undefined;
  const fields = svc.fields.filter((f) => more || !f.advanced);
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 8, paddingTop: 4 }}>
      {svc.note && <span style={small}>{svc.note}</span>}
      {!svc.available && (
        <span style={{ ...small, color: 'var(--accent)' }}>
          NEEDS {svc.requires.join(', ').toUpperCase() || 'AN EXTRA PACKAGE'}{' '}
          {svc.install && <button type="button" className="jv-chip" style={mini} onClick={() => send({ type: 'engine.install', sid: svc.sid })}>INSTALL</button>}
        </span>
      )}
      {fields.map((f) => (
        <label key={f.key} style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
          <span style={small}>{f.label.toUpperCase()}{f.required ? '' : ' · OPTIONAL'}{f.kind === 'secret' && f.set ? ' · SAVED' : ''}</span>
          <FieldInput f={f} value={values[f.key] ?? ''} onChange={(v) => setValue(f.key, v)} choices={(f.key === 'model' || f.key === 'voice_id') ? listed : undefined} />
        </label>
      ))}
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
        <button type="button" className="jv-chip" style={mini} onClick={() => send({ type: 'engine.test', sid: svc.sid, values })}>TEST</button>
        <button type="button" className="jv-chip" style={mini} onClick={() => send({ type: 'engine.test', sid: svc.sid, values, what: 'list' })}>LIST MODELS</button>
        {svc.fields.some((f) => f.advanced) && <button type="button" className="jv-chip" style={mini} onClick={() => setMore((m) => !m)}>{more ? 'LESS' : 'MORE'}</button>}
      </div>
      {test?.sid === svc.sid && <span style={{ fontSize: 12, lineHeight: '18px', color: test.ok ? '#5fe0a0' : 'var(--accent)' }}>{test.ok ? '✓ ' : '✕ '}{test.msg}</span>}
    </div>
  );
}

export function EngineTab() {
  const en = useHud((s) => s.engine);
  const [mode, setMode] = useState('gemini');
  const [key, setKey] = useState('');
  const [pipe, setPipe] = useState<Record<string, string>>({});
  const [sidecar, setSidecar] = useState('');
  const [policy, setPolicy] = useState('gemini_first');
  const [coding, setCoding] = useState('');
  const [creds, setCreds] = useState<Record<string, Record<string, string>>>({});
  useEffect(() => { send({ type: 'engine.refresh' }); }, []);
  useEffect(() => {
    if (!en) return;
    setMode(en.mode); setPipe(en.pipeline); setSidecar(en.sidecar); setPolicy(en.sidecar_policy || (en.sidecar_first ? 'local_first' : 'gemini_first')); setCoding(en.coding);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [en?.mode, JSON.stringify(en?.pipeline), en?.sidecar, en?.sidecar_first, en?.sidecar_policy, en?.coding]);
  const bySid = useMemo(() => {
    const m: Record<string, Service> = {};
    if (en) for (const k of ['stt', 'llm', 'tts'] as Slot[]) for (const s of en.services[k] || []) m[s.sid] = s;
    return m;
  }, [en]);
  if (!en) return <div style={rowBox}><span style={small}>Loading…</span></div>;

  const valuesOf = (sid: string): Record<string, string> => {
    const base = Object.fromEntries((bySid[sid]?.fields || []).map((f) => [f.key, f.kind === 'secret' ? '' : f.value ?? '']));
    return { ...base, ...(creds[sid] || {}) };
  };
  const setValue = (sid: string) => (k: string, v: string) => setCreds((c) => ({ ...c, [sid]: { ...valuesOf(sid), ...(c[sid] || {}), [k]: v } }));
  const picker = (kind: Slot, value: string, onChange: (v: string) => void, none = '— not set —') => (
    <select className="jv-input" value={value} onChange={(e) => onChange(e.target.value)}>
      <option value="">{none}</option>
      {(en.services[kind] || []).map((s) => <option key={s.sid} value={s.sid}>{s.label}{s.local ? ' · on this computer' : ''}{s.available ? '' : ' · needs install'}</option>)}
    </select>
  );
  // A service's form is drawn once. The THINKS slot draws it only in MY OWN SETUP: with Gemini Live
  // holding the conversation that section is hidden, and a background service that was also the
  // pipeline's model lost its form (model, LIST MODELS, TEST) altogether.
  const shownAbove = (sid: string) => mode === 'pipeline' && sid === pipe.llm;
  const save = () => send({
    type: 'engine.save', mode, gemini_key: key.trim() || undefined, pipeline: { stt: pipe.stt || '', llm: pipe.llm || '', tts: pipe.tts || '' },
    sidecar, sidecar_policy: policy, coding,
    creds: Object.fromEntries(Object.keys(creds).filter((sid) => bySid[sid]).map((sid) => [sid, valuesOf(sid)])),
  });

  const card = (value: string, title: string, body: string) => (
    <button type="button" role="radio" aria-checked={mode === value} onClick={() => setMode(value)} className="jv-chip"
      style={{ flex: 1, height: 'auto', padding: '10px 12px', textAlign: 'left', display: 'flex', flexDirection: 'column', gap: 4, borderColor: mode === value ? 'var(--accent)' : undefined }}>
      <span>{title}</span>
      <span style={{ ...small, letterSpacing: '0.02em', fontWeight: 400 }}>{body}</span>
    </button>
  );

  return (
    <div style={{ display: 'flex', flexDirection: 'column' }}>
      <div style={{ ...rowBox, gap: 10 }}>
        <span style={small}>WHAT HOLDS THE CONVERSATION</span>
        <div role="radiogroup" style={{ display: 'flex', gap: 8 }}>
          {card('gemini', 'GEMINI LIVE', 'Google’s voice model. Fastest, needs a Gemini key.')}
          {card('pipeline', 'MY OWN SETUP', 'Your own speech, model and voice. Can run fully on this computer.')}
        </div>
      </div>
      <LocalEngines talksWithGemini={mode === 'gemini'} />
      {mode === 'gemini' && (
        <div style={{ ...rowBox, gap: 6 }}>
          <span style={small}>GEMINI API KEY{en.gemini_key ? ' · SAVED' : ' · MISSING'}</span>
          <input className="jv-input" type="password" autoComplete="off" value={key} onChange={(e) => setKey(e.target.value)}
            placeholder={en.gemini_key ? 'Saved. Paste a new one to replace it' : 'Paste your key from aistudio.google.com'} />
        </div>
      )}
      {mode === 'pipeline' && SLOTS.map(([slot, name, what]) => (
        <div key={slot} style={{ ...rowBox, gap: 8 }}>
          <span style={small}>{name} · {what.toUpperCase()}</span>
          {picker(slot, pipe[slot] || '', (v) => setPipe((p) => ({ ...p, [slot]: v })))}
          {pipe[slot] && bySid[pipe[slot]] && <ServiceForm svc={bySid[pipe[slot]]} values={valuesOf(pipe[slot])} setValue={setValue(pipe[slot])} />}
        </div>
      ))}
      <div style={{ ...rowBox, gap: 8 }}>
        <span style={small}>BACKGROUND JOBS · ROUTINES, SUMMARIES, WEB SEARCH, DOCUMENTS · THIS COMPUTER ONLY</span>
        <span style={small}>Gemini Live always listens, speaks and holds the conversation. Pick a local model (Ollama with gemma4) only on a computer that can run it.</span>
        {picker('llm', sidecar, (v) => { if (v && !sidecar) setPolicy('local'); setSidecar(v); }, 'Gemini models (default)')}
        {sidecar && (
          <select className="jv-input" value={policy} onChange={(e) => setPolicy(e.target.value)}>
            <option value="local">Only this model. Never spend Gemini quota on background jobs</option>
            <option value="local_first">This model first, Gemini when it can’t answer</option>
            <option value="gemini_first">Gemini first, this model when Gemini can’t answer</option>
          </select>
        )}
        {sidecar && bySid[sidecar] && !shownAbove(sidecar) && <ServiceForm svc={bySid[sidecar]} values={valuesOf(sidecar)} setValue={setValue(sidecar)} />}
      </div>
      <div style={{ ...rowBox, gap: 8 }}>
        <span style={small}>WRITING CODE</span>
        {picker('llm', coding, setCoding, 'Same as background jobs')}
        {coding && bySid[coding] && coding !== sidecar && !shownAbove(coding) && <ServiceForm svc={bySid[coding]} values={valuesOf(coding)} setValue={setValue(coding)} />}
      </div>
      <div style={{ display: 'flex', alignItems: 'center', gap: 12, padding: '12px 16px 14px' }}>
        <button type="button" className="jv-chip" style={{ ...mini, borderColor: 'var(--accent)' }} onClick={save}>SAVE &amp; APPLY</button>
        {en.note && <span style={small}>{en.note}</span>}
      </div>
    </div>
  );
}
