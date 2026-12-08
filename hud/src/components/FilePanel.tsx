import { send } from '../api/socket';
import { useHud } from '../store';
import { CloseIcon, head, iconBtn, panelBox } from './Panels';

// The old window's drop box: hand JARVIS a file to read or a folder to code in.
// Choose one here, or drop it anywhere on the JARVIS window.
export function FilePanel() {
  const file = useHud((s) => s.file);
  const setPanel = useHud((s) => s.setPanel);
  const name = useHud((s) => s.settings.assistant_name) || 'JARVIS';
  return (
    <div className="in" style={{ ...panelBox, width: 360, display: 'flex', flexDirection: 'column' }}>
      <div style={head}>
        <span>FILE // WORKING ON</span>
        <button type="button" onClick={() => setPanel(null)} aria-label="Hide the file panel" style={iconBtn}><CloseIcon /></button>
      </div>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 12, padding: '14px 16px 16px' }}>
        {file.name ? (
          <div style={{ display: 'flex', alignItems: 'flex-start', gap: 12, padding: '10px 12px', border: '1px solid var(--line-soft)' }}>
            <div style={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column', gap: 4 }}>
              <span style={{ fontSize: 11, lineHeight: '16px', letterSpacing: '0.1em', color: 'var(--ink-label)' }}>{file.kind.toUpperCase()} · {file.detail}</span>
              <span style={{ fontSize: 14, lineHeight: '20px', fontWeight: 600, overflowWrap: 'anywhere' }}>{file.name}</span>
              <span style={{ fontSize: 12, lineHeight: '19px', color: 'var(--ink-body)' }}>{file.hint}</span>
            </div>
            <button type="button" onClick={() => send({ type: 'file.clear' })} aria-label={`Stop working on ${file.name}`} style={{ ...iconBtn, width: 32, height: 32 }}><CloseIcon /></button>
          </div>
        ) : (
          <span style={{ fontSize: 12, lineHeight: '19px', color: 'var(--ink-body)' }}>
            {file.hint || `Give ${name} a file to read, or a project folder to improve, fix or extend. You can also drop one anywhere on this window.`}
          </span>
        )}
        <div style={{ display: 'flex', gap: 8 }}>
          <button type="button" className="jv-chip" onClick={() => send({ type: 'file.pick', folder: false })}>CHOOSE FILE</button>
          <button type="button" className="jv-chip" onClick={() => send({ type: 'file.pick', folder: true })}>CHOOSE FOLDER</button>
        </div>
      </div>
    </div>
  );
}
