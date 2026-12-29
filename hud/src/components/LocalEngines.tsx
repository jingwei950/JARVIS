import { useEffect } from 'react';
import { send } from '../api/socket';
import type { LocalEnginesInfo, LocalModel, LocalRole, LocalStep } from '../api/types';
import { useHud } from '../store';
import { mini, rowBox, small } from './SetupPanel';

// LOCAL ENGINES: Magnitude (runs the model) and Hermes (does long jobs with it), set up with one
// button and kept running by JARVIS. Shown only on a computer that can run them.

const GOOD = '#5fe0a0', WARN = '#ffc15e', BAD = 'var(--accent)';
const MARK: Record<LocalStep['state'], [string, string]> = {
  todo: ['○', 'var(--ink-label)'], doing: ['●', WARN], done: ['✓', GOOD], failed: ['✕', BAD],
};
const WHERE: Record<LocalModel['where'], string> = {
  '': '', gpu: 'on the graphics card', ram: 'graphics card + memory', ssd: 'reads from the SSD, too slow to talk with',
};
const text = { fontSize: 12, lineHeight: '18px', color: 'var(--ink-body)' } as const;

function Step({ s }: { s: LocalStep }) {
  const [mark, color] = MARK[s.state];
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
      <div style={{ ...text, display: 'flex', gap: 8 }}>
        <span style={{ color, width: 12, flex: 'none', animation: s.state === 'doing' ? 'blink 1.4s ease-in-out infinite' : undefined }}>{mark}</span>
        <span style={{ flex: '0 0 96px', color: 'var(--ink)' }}>{s.name}</span>
        <span style={{ flex: 1, minWidth: 0, overflowWrap: 'anywhere', color: s.state === 'failed' ? BAD : undefined }}>{s.detail || s.what}</span>
      </div>
      {s.pct != null && (
        <div role="progressbar" aria-label={s.name} aria-valuenow={s.pct} aria-valuemin={0} aria-valuemax={100} style={{ height: 3, marginLeft: 20, background: 'var(--line-soft)' }}>
          <div style={{ width: `${s.pct}%`, height: 3, background: 'var(--ink)' }} />
        </div>
      )}
    </div>
  );
}

/** Graphics memory and RAM apart: a smaller model that must fit on the card can be the harder one to load. */
function takes(m: LocalModel): string {
  const card = m.card >= 5e7 ? `${(m.card / 1e9).toFixed(1)} GB graphics memory` : '';
  const ram = m.ram >= 5e8 ? `${(m.ram / 1e9).toFixed(1)} GB RAM` : card && 'no RAM';
  return [card, ram].filter(Boolean).join(' + ').replace('+ no', 'and no');
}

function facts(m: LocalModel): string {
  if (m.checking) return 'measuring…';
  if (!m.fits) return 'too big for this computer';
  return [
    m.smart != null ? `smart ${Math.round(m.smart)}%` : '', m.tps != null ? `${Math.round(m.tps)} tokens/s` : 'speed not known yet',
    WHERE[m.where], takes(m), m.installed ? (m.from_ollama ? 'from Ollama' : 'downloaded') : `${(m.size / 1e9).toFixed(1)} GB download`,
    m.room ? '' : 'not enough free disk',
  ].filter(Boolean).join(' · ');
}

const ROLES: [LocalRole, string][] = [['talking', 'TALKING'], ['brain', 'BRAIN']];

function Model({ m, en }: { m: LocalModel; en: LocalEnginesInfo }) {
  const cannot = (en.busy && !en.switching) || !m.fits || !m.room;
  const has = (role: LocalRole) => m.installed && m.id === (role === 'talking' ? en.model : en.brain_chosen && en.brain);
  const again = (role: LocalRole) => role === 'talking' && en.retry && has(role);
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
      <div style={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column' }}>
        <span style={{ ...text, color: 'var(--ink)' }}>{m.name} <span style={{ color: 'var(--ink-label)' }}>{m.quant}</span>
          {m.best && <span style={{ ...small, color: GOOD }}> · BEST FOR TALKING</span>}</span>
        <span style={small}>{facts(m)}</span>
      </div>
      {ROLES.map(([role, label]) => (
        <button key={role} type="button" className="jv-chip" aria-pressed={has(role)} disabled={has(role) ? en.busy : cannot}
          style={{ ...mini, flex: 'none', color: has(role) ? GOOD : undefined, borderColor: has(role) ? GOOD : undefined, opacity: cannot && !has(role) ? 0.45 : 1 }}
          title={has(role) && !again(role) ? 'Press to switch off' : undefined}
          aria-label={`${again(role) ? 'Try again: ' : has(role) ? 'Switch off: ' : ''}${m.installed ? '' : 'Download and '}use ${m.name} ${m.quant} for ${label.toLowerCase()}`}
          onClick={() => send(has(role) && !again(role) ? { type: 'engines.clear', role } : { type: 'engines.use', id: m.id, role })}>{!has(role) ? label : again(role) ? '↻ TALKING' : `✓ ${label}`}</button>
      ))}
    </div>
  );
}

/** THINKING for one role: only what its model offers, with the model's own default marked. */
function Thinking({ role, label, en }: { role: LocalRole; label: string; en: LocalEnginesInfo }) {
  const t = en.thinking[role];
  const model = en.models.find((m) => m.id === (role === 'talking' ? en.model : en.brain));
  if (!model || (!t.options.length && !t.note)) return null;
  const busy = role === 'brain' && en.busy;
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
      <div role="group" aria-label={`Thinking for ${label.toLowerCase()}`} style={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 6 }}>
        <span style={{ ...text, flex: '1 1 100%', minWidth: 0 }}><span style={{ color: 'var(--ink)' }}>{label}</span> {model.name}</span>
        <span style={small}>THINKING</span>
        {t.options.map((o) => (
          <button key={o} type="button" className="jv-chip" aria-pressed={o === t.using} disabled={busy}
            style={{ ...mini, flex: 'none', color: o === t.using ? GOOD : undefined, borderColor: o === t.using ? GOOD : undefined, opacity: busy ? 0.45 : 1 }}
            onClick={() => send({ type: 'engines.effort', role, effort: o })}>{o === 'none' ? 'OFF' : o.toUpperCase()}{o === t.default ? ' · DEFAULT' : ''}</button>
        ))}
      </div>
      {t.note && <span role="status" style={{ ...small, color: WARN }}>{t.note}</span>}
    </div>
  );
}

/** Models that run with less context, and limits set by hand: each with the way back. And whether the voice has room. */
function Limits({ en }: { en: LocalEnginesInfo }) {
  const row = { display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 8 } as const;
  return (
    <>
      {en.contexts.map((c) => (
        <div key={c.id} style={row}>
          <span style={small}>{c.name} got a smaller context, {c.size / 1024}K, to fit on the graphics card. It remembers less of a long talk.</span>
          <button type="button" className="jv-chip" disabled={en.busy} style={{ ...mini, flex: 'none' }} onClick={() => send({ type: 'engines.context', id: c.id })}>TRY NORMAL CONTEXT</button>
        </div>
      ))}
      {en.unreserved && <span style={small}>{en.unreserved}</span>}
      {en.own.length > 0 && (
        <div style={row}>
          <span style={small}>Set by hand: {en.own.join('; ')}.</span>
          <button type="button" className="jv-chip" disabled={en.busy} style={{ ...mini, flex: 'none', borderColor: 'var(--accent)' }} onClick={() => send({ type: 'engines.reset' })}>RESET TO AUTOMATIC</button>
        </div>
      )}
    </>
  );
}

/** RAM to leave for the browser and everything else. */
function KeepFree({ en }: { en: LocalEnginesInfo }) {
  const k = en.keep_free;
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
      <div role="group" aria-label="Keep free for other apps" style={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 6 }}>
        <span style={small}>KEEP FREE FOR OTHER APPS</span>
        {k.options.map((gb) => (
          <button key={gb} type="button" className="jv-chip" aria-pressed={gb === k.using}
            style={{ ...mini, flex: 'none', color: gb === k.using ? GOOD : undefined, borderColor: gb === k.using ? GOOD : undefined }}
            onClick={() => send({ type: 'engines.keep', size: gb })}>{gb} GB</button>
        ))}
      </div>
      <span style={small}>What is left when a model loads. Apps you open later use it up.</span>
      {k.own && <span style={small}>Not used: you gave Magnitude your own RAM limit of {k.own}.</span>}
      {en.tight && <span role="status" style={{ ...small, color: WARN }}>{en.tight}</span>}
    </div>
  );
}

export function LocalEngines({ talksWithGemini }: { talksWithGemini: boolean }) {
  const en = useHud((s) => s.engines);
  useEffect(() => { send({ type: 'engines.refresh' }); }, []);
  if (!en?.supported) return null;
  const running = en.steps.some((s) => s.id === 'magnitude' && s.state === 'done');
  const ready = running && en.steps.every((s) => s.id !== 'hermes' || s.state === 'done' || !en.model);
  return (
    <div style={{ ...rowBox, gap: 10 }}>
      <span style={small}>LOCAL ENGINES · RUN BY JARVIS ON THIS COMPUTER</span>
      <span style={text}>Magnitude runs the model, across the graphics card, memory and SSD. Hermes does long jobs with it: say “ask Hermes to…”.</span>
      {en.steps.map((s) => <Step key={s.id} s={s} />)}
      {ROLES.map(([role, label]) => <Thinking key={role} role={role} label={label} en={en} />)}
      {en.loaded && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
          <span style={small}>IN MEMORY NOW: {en.loaded.name}{en.loaded.where && ` · ${en.loaded.where}`}</span>
          {en.loaded.other && <span role="status" style={{ ...small, color: WARN }}>{en.loaded.other}</span>}
        </div>
      )}
      <Limits en={en} />
      {en.models.length > 0 && <KeepFree en={en} />}
      {en.models.length > 0 && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 8, paddingTop: 4 }}>
          <span style={small}>MODELS</span>
          {en.models.map((m) => <Model key={m.id} m={m} en={en} />)}
          <span style={small}>{en.model && en.model !== en.brain
            ? 'One model is in memory at a time. The brain loads when Hermes starts a job and answers you meanwhile; then the talking model comes back.'
            : 'TALKING answers you. BRAIN does Hermes’s long jobs; with none chosen the talking model does them. Press a chosen one again to switch it off.'}</span>
        </div>
      )}
      <div style={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
        {en.busy && <button type="button" className="jv-chip" style={mini} onClick={() => send({ type: 'engines.cancel' })}>STOP</button>}
        {!en.busy && !ready && (
          <button type="button" className="jv-chip" style={{ ...mini, borderColor: 'var(--accent)' }} onClick={() => send({ type: 'engines.setup' })}>{en.enabled ? 'START' : 'SET UP'}</button>
        )}
        {!en.busy && en.enabled && <button type="button" className="jv-chip" style={mini} onClick={() => send({ type: 'engines.off' })}>TURN OFF</button>}
        {en.note && <span style={{ ...small, flex: 1 }}>{en.note}</span>}
      </div>
      {en.model && talksWithGemini && <span style={small}>Hermes uses the BRAIN model now. To talk with the TALKING model, choose MY OWN SETUP above.</span>}
    </div>
  );
}
