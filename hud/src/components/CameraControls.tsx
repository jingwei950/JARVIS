// The camera card's source picker: the cameras this computer has, by name (iPhone through
// Continuity Camera, the MacBook's own camera, USB and virtual ones), from /api/cameras.
import { useEffect, useState } from 'react';
import { send } from '../api/socket';
import { useHud } from '../store';
import { ACCENTS } from '../theme/tokens';

interface CameraInfo { index: number; name: string; kind: 'iphone' | 'mac' | 'virtual' | 'external'; label: string; current: boolean }

export function ChevronIcon({ up }: { up: boolean }) {
  return (
    <svg aria-hidden="true" viewBox="0 0 24 24" style={{ width: 16, height: 16, fill: 'none', stroke: 'currentColor', strokeWidth: 1.6, strokeLinecap: 'round', strokeLinejoin: 'round' }}>
      <path d={up ? 'M6 15l6-6 6 6' : 'M6 9l6 6 6-6'} />
    </svg>
  );
}

/** The cameras this computer has, by name: pick the one the live view shows. */
export function CameraMenu({ onClose }: { onClose: () => void }) {
  const accent = useHud((s) => s.settings.hud?.accent) || ACCENTS.pink;
  const source = useHud((s) => s.camera.source);
  const [cams, setCams] = useState<CameraInfo[] | null>(null);
  useEffect(() => {  // again when the camera changes (by voice, or from another window)
    fetch('/api/cameras').then((r) => r.json()).then((j) => setCams(j.cameras || [])).catch(() => setCams([]));
  }, [source]);
  const kindNote = (c: CameraInfo) => (c.kind === 'virtual' ? 'VIRTUAL' : c.kind === 'external' ? 'USB' : '');
  return (
    <div className="in" role="menu" aria-label="Cameras" style={{ position: 'absolute', left: -1, top: 'calc(100% + 8px)', width: 320, padding: 6, display: 'flex', flexDirection: 'column', gap: 2, border: '1px solid rgba(143,208,255,0.75)', background: 'rgba(5,9,15,0.95)', boxShadow: '0 0 14px rgba(110,180,255,0.25)' }}>
      <span style={{ padding: '8px 10px 4px', fontSize: 11, lineHeight: '16px', fontWeight: 600, letterSpacing: '0.1em', color: 'var(--ink-label)' }}>CAMERA // SOURCE</span>
      {cams === null && <span style={{ padding: '8px 10px', fontSize: 12, color: 'var(--ink-label)' }}>Looking for cameras.</span>}
      {cams && cams.length === 0 && <span style={{ padding: '8px 10px', fontSize: 12, color: 'var(--ink-label)' }}>No camera is connected.</span>}
      {cams && cams.map((c) => (
        <button key={c.index} type="button" role="menuitemradio" aria-checked={c.current}
          onClick={() => { if (!c.current) send({ type: 'camera.select', name: c.name }); onClose(); }}
          style={{ display: 'flex', alignItems: 'center', gap: 12, minHeight: 44, padding: '6px 10px', border: `1px solid ${c.current ? 'var(--line-control)' : 'transparent'}`, background: 'transparent', color: 'var(--ink)', textAlign: 'left' }}>
          <span style={{ flex: 'none', width: 8, height: 8, background: c.current ? accent : 'transparent', border: `1px solid ${c.current ? accent : 'var(--line-control)'}` }} />
          <span style={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column', gap: 2 }}>
            <span style={{ fontSize: 12, lineHeight: '16px', letterSpacing: '0.08em' }}>{c.label}</span>
            {c.label !== c.name.toUpperCase() && <span style={{ fontSize: 11, lineHeight: '16px', color: 'var(--ink-label)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{c.name}</span>}
          </span>
          <span style={{ fontSize: 11, color: 'var(--ink-label)' }}>{c.current ? 'IN USE' : kindNote(c)}</span>
        </button>
      ))}
    </div>
  );
}
