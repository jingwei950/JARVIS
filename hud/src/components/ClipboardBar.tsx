import { useEffect } from 'react';
import { send } from '../api/socket';
import { useHud } from '../store';
import { CloseIcon, iconBtn } from './Panels';

// Copy some text anywhere and JARVIS offers to do something with it, as the old window did.
// Goes away on its own after 20 seconds.
const ACTIONS: [string, string][] = [['translate', 'TRANSLATE'], ['summarise', 'SUMMARISE'], ['explain', 'EXPLAIN'], ['fix', 'FIX']];

export function ClipboardBar() {
  const clip = useHud((s) => s.clipboard);
  const hide = () => useHud.setState({ clipboard: { preview: '', chars: 0 } });
  useEffect(() => {
    if (!clip.preview) return;
    const t = window.setTimeout(hide, 20000);
    return () => clearTimeout(t);
  }, [clip.preview]);
  if (!clip.preview) return null;
  return (
    <div className="in" role="region" aria-label="Copied text" style={{ position: 'absolute', left: '50%', bottom: 96, transform: 'translateX(-50%)', zIndex: 6, width: 520, boxSizing: 'border-box',
      border: '1px solid rgba(143,208,255,0.75)', background: 'rgba(5,9,15,0.95)', boxShadow: '0 0 14px rgba(110,180,255,0.25)', padding: '8px 8px 12px 16px', display: 'flex', flexDirection: 'column', gap: 8 }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
        <span style={{ flex: 1, fontSize: 11, lineHeight: '16px', fontWeight: 600, letterSpacing: '0.1em', color: 'var(--ink-label)' }}>CLIPBOARD // {clip.chars} CHARACTERS</span>
        <button type="button" onClick={hide} aria-label="Dismiss" style={{ ...iconBtn, width: 32, height: 32 }}><CloseIcon /></button>
      </div>
      <span style={{ fontSize: 12, lineHeight: '18px', color: 'var(--ink-body)', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis', paddingRight: 8 }}>{clip.preview}</span>
      <div style={{ display: 'flex', gap: 8 }}>
        {ACTIONS.map(([id, label]) => (
          <button key={id} type="button" className="jv-chip" style={{ height: 28, padding: '0 10px' }} onClick={() => send({ type: 'clipboard.action', action: id })}>{label}</button>
        ))}
      </div>
    </div>
  );
}
