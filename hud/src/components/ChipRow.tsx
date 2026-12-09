import { useEffect } from 'react';
import type { CSSProperties, ReactNode } from 'react';
import { send } from '../api/socket';
import { useHud } from '../store';

const SHOW_CLEAR_AND_CAMERA = false;

export const chip = (active: boolean): CSSProperties => ({
  position: 'relative', height: 34, padding: '0 12px', border: `1px solid ${active ? 'var(--accent)' : 'var(--line-control)'}`,
  background: 'var(--plate-chip)', color: 'var(--ink)', fontSize: 11, fontWeight: 600, letterSpacing: '0.1em',
});

function Chip({ active = false, onClick, children, label }: { active?: boolean; onClick: () => void; children: ReactNode; label?: string }) {
  return (
    <button type="button" aria-pressed={active} aria-label={label} onClick={onClick} style={chip(active)}>
      {children}
    </button>
  );
}

// In the JARVIS window (pywebview) the window itself is maximised; in a browser tab, full screen.
function toggleMaximise() {
  if ((window as unknown as { pywebview?: unknown }).pywebview) { send({ type: 'window.maximise' }); return; }
  const on = !!document.fullscreenElement;
  (on ? document.exitFullscreen() : document.documentElement.requestFullscreen()).catch(() => undefined);
  useHud.setState({ maximised: !on });
}

function MaxIcon({ on }: { on: boolean }) {
  return (
    <svg aria-hidden="true" viewBox="0 0 16 16" style={{ width: 14, height: 14, fill: 'none', stroke: 'currentColor', strokeWidth: 1.5, strokeLinecap: 'square', display: 'block' }}>
      {on
        ? <path d="M6 2v4H2M10 2v4h4M6 14v-4H2M10 14v-4h4" />
        : <path d="M2 6V2h4M14 6V2h-4M2 10v4h4M14 10v4h-4" />}
    </svg>
  );
}

export function ChipRow({ soundOn, onSound, onTidy, onClear }: {
  soundOn: boolean | null; onSound: () => void; onTidy: () => void; onClear: () => void;
}) {
  const panel = useHud((s) => s.panel);
  const setPanel = useHud((s) => s.setPanel);
  const unread = useHud((s) => s.unread);
  const muted = useHud((s) => s.muted);
  const camera = useHud((s) => s.camera);
  const connected = useHud((s) => s.connected);
  const file = useHud((s) => s.file.name);
  const maximised = useHud((s) => s.maximised);
  const agents = useHud((s) => s.agents);
  const crew = useHud((s) => s.crew);
  useEffect(() => {
    const sync = () => { if (!(window as unknown as { pywebview?: unknown }).pywebview) useHud.setState({ maximised: !!document.fullscreenElement }); };
    document.addEventListener('fullscreenchange', sync);
    return () => document.removeEventListener('fullscreenchange', sync);
  }, []);

  return (
    <div style={{ position: 'absolute', right: 48, top: 28, zIndex: 6, display: 'flex', alignItems: 'center', gap: 8 }}>
      {!connected && (
        <span style={{ paddingRight: 8, fontSize: 11, letterSpacing: '0.08em', color: 'var(--ink-muted)' }}>RECONNECTING</span>
      )}
      {crew.items.length > 0 && (
        <Chip active={!!crew.view} onClick={() => useHud.setState({ crew: { ...crew, view: crew.view ? '' : 'crew' } })} label="Your agents">
          CREW {crew.items.length}
        </Chip>
      )}
      {crew.items.length === 0 && agents.items.length > 0 && (
        <Chip active={agents.open} onClick={() => send({ type: agents.open ? 'agents.close' : 'agents.open' })} label="Multi-agent mode">
          AGENTS {agents.items.filter((a) => a.status === 'running').length || ''}
        </Chip>
      )}
      <Chip active={panel === 'history'} onClick={() => setPanel(panel === 'history' ? null : 'history')}>
        HISTORY
        {unread > 0 && panel !== 'history' && (
          <span aria-label={`${unread} unread`} style={{ position: 'absolute', right: -5, top: -5, minWidth: 14, height: 14, padding: '0 3px', boxSizing: 'border-box', background: 'var(--accent)', color: 'var(--ground)', fontSize: 9, lineHeight: '14px', textAlign: 'center' }}>{unread}</span>
        )}
      </Chip>
      <Chip active={panel === 'routines'} onClick={() => setPanel(panel === 'routines' ? null : 'routines')}>ROUTINES</Chip>
      <Chip active={panel === 'plugins'} onClick={() => setPanel(panel === 'plugins' ? null : 'plugins')}>PLUGINS</Chip>
      <Chip active={panel === 'file' || !!file} onClick={() => setPanel(panel === 'file' ? null : 'file')} label={file ? `File: ${file}` : 'Give JARVIS a file or folder'}>{file ? 'FILE ●' : 'FILE'}</Chip>
      <Chip onClick={onTidy}>TIDY</Chip>
      <Chip active={panel === 'setup'} onClick={() => setPanel(panel === 'setup' ? null : 'setup')}>SETUP</Chip>
      <Chip active={panel === 'look'} onClick={() => setPanel(panel === 'look' ? null : 'look')}>LOOK</Chip>
      <Chip active={!!soundOn} onClick={onSound}>{soundOn === null ? 'ENABLE SOUND' : soundOn ? 'SOUND ON' : 'SOUND OFF'}</Chip>
      <Chip active={muted} onClick={() => send({ type: 'mic.toggle' })} label={muted ? 'Unmute the microphone' : 'Mute the microphone'}>{muted ? 'MUTED' : 'MIC'}</Chip>
      <Chip active={maximised} onClick={toggleMaximise} label={maximised ? 'Restore the window size' : 'Maximise the window'}><MaxIcon on={maximised} /></Chip>
      {/* CLEAR VIEW and CAMERA are hidden until they are specced as features. */}
      {SHOW_CLEAR_AND_CAMERA && <Chip onClick={onClear}>CLEAR VIEW</Chip>}
      {SHOW_CLEAR_AND_CAMERA && <Chip active={camera.open} onClick={() => send({ type: 'camera.toggle' })}>CAMERA</Chip>}
      {SHOW_CLEAR_AND_CAMERA && camera.open && camera.source && (
        <span style={{ paddingLeft: 8, fontSize: 11, letterSpacing: '0.08em', color: 'var(--ink-muted)' }}>SOURCE: {camera.source}</span>
      )}
    </div>
  );
}
