import { useEffect } from 'react';
import { send } from '../api/socket';
import type { LocalModel, LocalStep } from '../api/types';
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

function facts(m: LocalModel): string {
  if (m.checking) return 'measuring…';
  if (!m.fits) return 'too big for this computer';
  return [
    m.smart != null ? `smart ${Math.round(m.smart)}%` : '', m.tps != null ? `${Math.round(m.tps)} tokens/s` : 'measuring speed…',
    WHERE[m.where], m.installed ? (m.from_ollama ? 'from Ollama' : 'downloaded') : `${(m.size / 1e9).toFixed(1)} GB download`,
    m.room ? '' : 'not enough free disk',
  ].filter(Boolean).join(' · ');
}

function Model({ m, inUse, busy }: { m: LocalModel; inUse: boolean; busy: boolean }) {
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
      <div style={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column' }}>
        <span style={{ ...text, color: 'var(--ink)' }}>{m.name} <span style={{ color: 'var(--ink-label)' }}>{m.quant}</span>
          {m.best && <span style={{ ...small, color: GOOD }}> · BEST FOR TALKING</span>}</span>
        <span style={small}>{facts(m)}</span>
      </div>
      {inUse ? <span style={{ ...small, color: GOOD }}>IN USE</span> : (
        <button type="button" className="jv-chip" style={{ ...mini, flex: 'none', opacity: busy || !m.fits || !m.room ? 0.45 : 1 }} disabled={busy || !m.fits || !m.room}
          aria-label={`Use ${m.name} ${m.quant}`} onClick={() => send({ type: 'engines.use', id: m.id })}>{m.installed ? 'USE' : 'GET & USE'}</button>
      )}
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
      {en.models.length > 0 && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 8, paddingTop: 4 }}>
          <span style={small}>MODELS</span>
          {en.models.map((m) => <Model key={m.id} m={m} inUse={m.id === en.model && m.installed} busy={en.busy} />)}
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
      {en.model && talksWithGemini && <span style={small}>Hermes uses this model now. To talk with it too, choose MY OWN SETUP above.</span>}
    </div>
  );
}
