import { useCallback, useEffect, useRef, useState } from 'react';
import { send } from '../api/socket';
import { useHud } from '../store';
import { LOOKS } from '../reticle/engine';
import { ACCENTS } from '../theme/tokens';
import { CameraMenu, ChevronIcon } from './CameraControls';
import { FocusBoxes, FOCUS_MOVE, toStage, viewTransform, zoomTo, type Frame } from './CameraFocus';

export const panelBox = {
  position: 'absolute' as const, right: 48, top: 74, zIndex: 7, boxSizing: 'border-box' as const,
  border: '1px solid rgba(143,208,255,0.75)', background: 'rgba(5,9,15,0.95)', boxShadow: '0 0 14px rgba(110,180,255,0.25)',
};
export const head = {
  flex: 'none', display: 'flex', alignItems: 'center', justifyContent: 'space-between', height: 44, padding: '0 4px 0 16px',
  borderBottom: '1px solid var(--line-soft)', fontSize: 11, fontWeight: 600, letterSpacing: '0.1em', color: 'var(--ink-label)',
} as const;

export function CloseIcon() {
  return (
    <svg aria-hidden="true" viewBox="0 0 24 24" style={{ width: 18, height: 18, fill: 'none', stroke: 'currentColor', strokeWidth: 1.6, strokeLinecap: 'round' }}>
      <path d="M6 6l12 12" /><path d="M18 6L6 18" />
    </svg>
  );
}

export const iconBtn = { width: 44, height: 44, border: 0, background: 'transparent', color: 'var(--ink)', display: 'flex', alignItems: 'center', justifyContent: 'center' } as const;

export function HistoryPanel() {
  const messages = useHud((s) => s.messages);
  const setPanel = useHud((s) => s.setPanel);
  const [text, setText] = useState('');
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => { input.current?.focus(); }, []);
  const list = messages.slice().reverse();

  return (
    <div className="in" style={{ ...panelBox, width: 360, maxHeight: 460, display: 'flex', flexDirection: 'column', overflow: 'hidden' }}>
      <div style={head}>
        <span>HISTORY // CONVERSATION</span>
        <button type="button" onClick={() => setPanel(null)} aria-label="Hide the history" style={iconBtn}><CloseIcon /></button>
      </div>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 14, padding: '14px 16px 16px', overflowY: 'auto' }}>
        {list.length === 0 && <span style={{ fontSize: 12, lineHeight: '19px', color: 'var(--ink-label)' }}>Nothing said yet.</span>}
        {list.map((m, i) => (
          <div key={list.length - i} style={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
            <span style={{ fontSize: 11, lineHeight: '16px', letterSpacing: '0.08em', color: 'var(--ink-label)' }}>{m.who.toUpperCase()} · {m.at}</span>
            <span style={{ fontSize: 13, lineHeight: '20px' }}>{m.text}</span>
          </div>
        ))}
      </div>
      <form
        style={{ flex: 'none', padding: '10px 16px 14px', borderTop: '1px solid var(--line-soft)' }}
        onSubmit={(e) => { e.preventDefault(); const t = text.trim(); if (t) { send({ type: 'input.text', text: t }); setText(''); } }}
      >
        <label htmlFor="cmd" style={{ position: 'absolute', width: 1, height: 1, overflow: 'hidden', clipPath: 'inset(50%)' }}>Type a command</label>
        <input id="cmd" ref={input} className="jv-input" type="text" placeholder="Type a command" value={text} onChange={(e) => setText(e.target.value)} autoComplete="off" />
      </form>
    </div>
  );
}

const NAMES: Record<string, string> = { reticle: 'RETICLE', armillary: 'ARMILLARY', eclipse: 'ECLIPSE', constellation: 'CONSTELLATION', galaxy: 'GALAXY' };

export function LookMenu() {
  const hud = useHud((s) => s.settings.hud) || {};
  const setPanel = useHud((s) => s.setPanel);
  const look = hud.look || 'reticle';
  const accent = hud.accent || ACCENTS.pink;
  const pick = (patch: Record<string, string>) => send({ type: 'settings.update', patch: { hud: { ...hud, ...patch } } });

  return (
    <div className="in" style={{ ...panelBox, width: 260, padding: 6, display: 'flex', flexDirection: 'column', gap: 2 }}>
      <span style={{ padding: '8px 10px 4px', fontSize: 11, lineHeight: '16px', fontWeight: 600, letterSpacing: '0.1em', color: 'var(--ink-label)' }}>LOOK</span>
      {LOOKS.map((k) => {
        const on = k === look;
        return (
          <button key={k} type="button" aria-pressed={on} onClick={() => { pick({ look: k }); setPanel(null); }}
            style={{ display: 'flex', alignItems: 'center', gap: 12, height: 44, padding: '0 10px', border: `1px solid ${on ? 'var(--line-control)' : 'transparent'}`, background: 'transparent', color: 'var(--ink)', fontSize: 12, letterSpacing: '0.08em', textAlign: 'left' }}>
            <span style={{ flex: 'none', width: 8, height: 8, background: on ? accent : 'transparent', border: `1px solid ${on ? accent : 'var(--line-control)'}` }} />
            <span style={{ flex: 1 }}>{NAMES[k]}</span>
            <span style={{ fontSize: 11, color: 'var(--ink-label)' }}>{k === 'reticle' ? 'DEFAULT' : ''}</span>
          </button>
        );
      })}
      <span style={{ padding: '10px 10px 4px', fontSize: 11, lineHeight: '16px', fontWeight: 600, letterSpacing: '0.1em', color: 'var(--ink-label)' }}>ACCENT</span>
      <div style={{ display: 'flex', gap: 8, padding: '4px 10px 8px' }}>
        {Object.entries(ACCENTS).map(([name, hex]) => (
          <button key={name} type="button" aria-label={`${name} accent`} aria-pressed={hex.toLowerCase() === accent.toLowerCase()} onClick={() => pick({ accent: hex })}
            style={{ width: 28, height: 28, padding: 0, border: `1px solid ${hex.toLowerCase() === accent.toLowerCase() ? 'var(--ink-white)' : 'var(--line-control)'}`, background: 'transparent', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
            <span style={{ width: 14, height: 14, background: hex }} />
          </button>
        ))}
      </div>
      <span style={{ marginTop: 4, padding: '8px 10px 6px', borderTop: '1px solid rgba(143,208,255,0.2)', fontSize: 11, lineHeight: '16px', letterSpacing: '0.08em', color: 'var(--ink-muted)' }}>BUILT ON MARK-LVII BY FATIHMAKES</span>
    </div>
  );
}

export function ConfirmBanner() {
  const confirm = useHud((s) => s.confirm);
  if (!confirm) return null;
  const answer = (yes: boolean) => send({ type: 'confirm.answer', id: confirm.id, yes });
  return (
    <div className="in" role="alertdialog" aria-label="Confirm" style={{ position: 'absolute', left: 470, top: 96, zIndex: 8, width: 500, boxSizing: 'border-box', padding: '14px 16px', border: '1px solid var(--accent)', background: 'var(--plate)', boxShadow: 'var(--halo)', display: 'flex', flexDirection: 'column', gap: 12 }}>
      <span style={{ fontSize: 11, lineHeight: '16px', fontWeight: 600, letterSpacing: '0.1em', color: 'var(--ink-label)' }}>CONFIRM // ACTION</span>
      <span style={{ fontSize: 13, lineHeight: '20px' }}>{confirm.question}</span>
      <div style={{ display: 'flex', gap: 8 }}>
        <button type="button" className="jv-chip" style={{ borderColor: 'var(--accent)' }} onClick={() => answer(true)}>CONFIRM</button>
        <button type="button" className="jv-chip" onClick={() => answer(false)}>CANCEL</button>
      </div>
    </div>
  );
}

/** The live camera, full screen behind the HUD, its edges fading into the dark. Objects JARVIS picks out
 * get boxes over it, and it can zoom in on them (CameraFocus.tsx). */
export function CameraBackdrop() {
  const open = useHud((s) => s.camera.open);
  // The MacBook camera faces you, so it is shown as a mirror; the iPhone's back camera is not.
  const mirror = useHud((s) => s.camera.source) !== 'IPHONE';
  const focus = useHud((s) => s.focus);
  const [opened, setOpened] = useState(0);
  const [live, setLive] = useState(false);
  const [problem, setProblem] = useState('');
  const [frame, setFrame] = useState<Frame>({ w: 16, h: 9 });
  // WebKit keeps loading an MJPEG stream after its <img> leaves the page, which kept the camera on:
  // drop the source as the picture goes so the connection closes.
  const img = useRef<HTMLImageElement | null>(null);
  const imgRef = useCallback((el: HTMLImageElement | null) => {
    if (!el && img.current) img.current.removeAttribute('src');
    img.current = el;
  }, []);
  useEffect(() => {
    if (open) { setOpened(Date.now()); setLive(false); setProblem(''); }
  }, [open]);
  if (!open) return null;
  const failed = () => {
    setLive(false);
    fetch('/api/camera/status').then((r) => r.json())
      .then((j) => setProblem(String(j.error || 'The camera stopped.')))
      .catch(() => setProblem('The camera stopped.'));
  };
  const view = zoomTo(focus.zoom ? toStage(focus.zoom, frame, mirror) : null);
  // Edges fade on an eased curve, sides and top/bottom separately (intersected), so there is no line
  // where the fade starts: the middle stays fully clear. The fade stays put while the picture zooms.
  const ease = (dir: string) => `linear-gradient(${dir}, transparent 0%, rgba(0,0,0,0.08) 3%, rgba(0,0,0,0.25) 7%, rgba(0,0,0,0.5) 12%, rgba(0,0,0,0.75) 17%, rgba(0,0,0,0.92) 22%, #000 27%, #000 73%, rgba(0,0,0,0.92) 78%, rgba(0,0,0,0.75) 83%, rgba(0,0,0,0.5) 88%, rgba(0,0,0,0.25) 93%, rgba(0,0,0,0.08) 97%, transparent 100%)`;
  const fade = `${ease('to right')}, ${ease('to bottom')}`;
  return (
    <div aria-hidden="true" style={{ position: 'absolute', inset: 0, pointerEvents: 'none' }}>
      {!problem && (
        <div style={{ position: 'absolute', inset: 0, overflow: 'hidden', WebkitMaskImage: fade, maskImage: fade, WebkitMaskComposite: 'source-in', maskComposite: 'intersect',
          opacity: live ? 1 : 0, transition: 'opacity 0.6s ease-out' }}>
          <div style={{ position: 'absolute', inset: 0, transformOrigin: '0 0', transform: viewTransform(view), transition: `transform ${FOCUS_MOVE}` }}>
            <img ref={imgRef} src={`/api/camera.mjpg?t=${opened}`} alt="" onError={(e) => { if (e.currentTarget.getAttribute('src')) failed(); }}
              onLoad={(e) => {
                setLive(true);
                const { naturalWidth: w, naturalHeight: h } = e.currentTarget;
                if (w && h && (w !== frame.w || h !== frame.h)) setFrame({ w, h });
              }}
              style={{ position: 'absolute', inset: 0, width: '100%', height: '100%', objectFit: 'cover', transform: mirror ? 'scaleX(-1)' : 'none' }} />
          </div>
        </div>
      )}
      {!problem && live && <FocusBoxes boxes={focus.boxes} frame={frame} mirror={mirror} view={view} />}
    </div>
  );
}

/** The camera's label (which opens the list of cameras) and close button, and why there is no picture when there isn't one. */
export function CameraCard() {
  const camera = useHud((s) => s.camera);
  const [problem, setProblem] = useState('');
  const [menu, setMenu] = useState(false);
  useEffect(() => { if (!camera.open) setMenu(false); }, [camera.open]);
  useEffect(() => {
    if (!menu) return;
    const esc = (e: KeyboardEvent) => { if (e.key === 'Escape') setMenu(false); };
    window.addEventListener('keydown', esc);
    return () => window.removeEventListener('keydown', esc);
  }, [menu]);
  useEffect(() => {
    if (!camera.open) { setProblem(''); return; }
    const t = setInterval(() => {
      fetch('/api/camera/status').then((r) => r.json()).then((j) => setProblem(String(j.error || ''))).catch(() => {});
    }, 2000);
    return () => clearInterval(t);
  }, [camera.open]);
  if (!camera.open) return null;
  return (
    <>
      <div className="in" style={{ position: 'absolute', left: 40, top: 32, zIndex: 6, display: 'flex', alignItems: 'center', gap: 4, border: '1px solid rgba(143,208,255,0.45)', background: 'rgba(5,9,15,0.6)' }}>
        <button type="button" onClick={() => setMenu(!menu)} aria-haspopup="menu" aria-expanded={menu} aria-label={`Camera: ${camera.source || 'live'}. Choose the camera`}
          style={{ display: 'flex', alignItems: 'center', gap: 8, height: 44, padding: '0 6px 0 14px', border: 0, background: 'transparent', color: 'var(--ink-label)', fontSize: 11, lineHeight: '16px', fontWeight: 600, letterSpacing: '0.1em' }}>
          <span>CAMERA // {camera.source || 'LIVE'}</span>
          <ChevronIcon up={menu} />
        </button>
        <button type="button" onClick={() => send({ type: 'camera.toggle' })} aria-label="Close the camera" style={iconBtn}><CloseIcon /></button>
        {menu && <CameraMenu onClose={() => setMenu(false)} />}
      </div>
      {problem && (
        <div style={{ position: 'absolute', left: 420, top: 400, width: 600, zIndex: 4, display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 8, textAlign: 'center' }}>
          <span style={{ fontSize: 13, lineHeight: '20px' }}>No camera picture</span>
          <span style={{ fontSize: 12, lineHeight: '18px', color: 'var(--ink-label)' }}>{problem}</span>
        </div>
      )}
    </>
  );
}

export function EdgeGlow() {
  const listening = useHud((s) => s.state === 'listening');
  return (
    <div aria-hidden="true" style={{ position: 'absolute', left: 0, top: 0, width: 1440, height: 900, zIndex: 5, opacity: listening ? 1 : 0, transition: 'opacity 0.45s ease-out', pointerEvents: 'none' }}>
      <div className="jv-edge" />
    </div>
  );
}
