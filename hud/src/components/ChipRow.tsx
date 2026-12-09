import { useEffect, useRef, useState } from 'react';
import type { CSSProperties, KeyboardEvent, ReactNode } from 'react';
import { send } from '../api/socket';
import { useHud } from '../store';
import { panelBox } from './Panels';

// CLEAR VIEW stays hidden until it is specced as a feature.
const SHOW_CLEAR_VIEW = false;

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

type MenuId = 'work' | 'view' | 'system';
type Item = { key: string; label: string; note?: string; on?: boolean; hint?: string; run: () => void; keepOpen?: boolean };

function Caret({ open }: { open: boolean }) {
  return (
    <svg aria-hidden="true" viewBox="0 0 24 24" style={{ width: 12, height: 12, marginLeft: 8, fill: 'none', stroke: 'currentColor', strokeWidth: 1.6, strokeLinecap: 'round', strokeLinejoin: 'round', verticalAlign: '-1px', transform: open ? 'rotate(180deg)' : 'none', transition: 'transform .2s ease-out' }}>
      <path d="M6 9l6 6 6-6" />
    </svg>
  );
}

/** A dropdown under its chip: the design's LOOK menu (drops 8px in 0.2s, 44px rows, a note on the right). */
function Menu({ id, title, items, onClose }: { id: string; title: string; items: Item[]; onClose: () => void }) {
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => { box.current?.querySelector<HTMLButtonElement>('button')?.focus(); }, []);
  const move = (e: KeyboardEvent) => {
    const btns = Array.from(box.current?.querySelectorAll<HTMLButtonElement>('button') || []);
    const i = btns.indexOf(document.activeElement as HTMLButtonElement);
    if (e.key === 'ArrowDown') { e.preventDefault(); btns[(i + 1) % btns.length]?.focus(); }
    if (e.key === 'ArrowUp') { e.preventDefault(); btns[(i - 1 + btns.length) % btns.length]?.focus(); }
    if (e.key === 'Escape') { e.preventDefault(); onClose(); }
  };
  return (
    <div ref={box} id={id} role="menu" aria-label={title} onKeyDown={move} className="in"
      style={{ ...panelBox, position: 'absolute', right: 0, top: 46, width: 260, padding: 6, display: 'flex', flexDirection: 'column', gap: 2 }}>
      <span style={{ padding: '8px 10px 4px', fontSize: 11, lineHeight: '16px', fontWeight: 600, letterSpacing: '0.1em', color: 'var(--ink-label)' }}>{title}</span>
      {items.map((it) => (
        <button key={it.key} type="button" role="menuitem" aria-label={it.hint} className="jv-menu-item"
          onClick={() => { it.run(); if (!it.keepOpen) onClose(); }}
          style={{ display: 'flex', alignItems: 'center', gap: 12, height: 44, padding: '0 10px', border: `1px solid ${it.on ? 'var(--line-control)' : 'transparent'}`, background: 'transparent', color: 'var(--ink)', fontSize: 12, letterSpacing: '0.08em', textAlign: 'left' }}>
          <span style={{ flex: 'none', width: 8, height: 8, background: it.on ? 'var(--accent)' : 'transparent', border: `1px solid ${it.on ? 'var(--accent)' : 'var(--line-control)'}` }} />
          <span style={{ flex: 1 }}>{it.label}</span>
          {it.note && <span style={{ fontSize: 11, color: 'var(--ink-label)', fontVariantNumeric: 'tabular-nums' }}>{it.note}</span>}
        </button>
      ))}
    </div>
  );
}

function GroupChip({ id, title, open, active, dot, onToggle, onClose, items }: {
  id: MenuId; title: string; open: boolean; active: boolean; dot?: boolean; onToggle: () => void; onClose: () => void; items: Item[];
}) {
  return (
    <div data-group={id} style={{ position: 'relative' }}>
      <button type="button" aria-haspopup="menu" aria-expanded={open} aria-controls={open ? `menu-${id}` : undefined} onClick={onToggle}
        style={{ ...chip(open || active), display: 'flex', alignItems: 'center' }}>
        {title}<Caret open={open} />
        {dot && <span aria-hidden="true" style={{ position: 'absolute', right: -4, top: -4, width: 8, height: 8, background: 'var(--accent)' }} />}
      </button>
      {open && <Menu id={`menu-${id}`} title={title} items={items} onClose={onClose} />}
    </div>
  );
}

const LOOK_NAMES: Record<string, string> = { reticle: 'RETICLE', armillary: 'ARMILLARY', eclipse: 'ECLIPSE', constellation: 'CONSTELLATION', galaxy: 'GALAXY' };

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
  const look = useHud((s) => s.settings.hud?.look) || 'reticle';
  const [menu, setMenu] = useState<MenuId | null>(null);
  const row = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const sync = () => { if (!(window as unknown as { pywebview?: unknown }).pywebview) useHud.setState({ maximised: !!document.fullscreenElement }); };
    document.addEventListener('fullscreenchange', sync);
    return () => document.removeEventListener('fullscreenchange', sync);
  }, []);
  // A click or tap anywhere outside the open menu and its chip closes it. Listen in the capture
  // phase so cards, panels or the reticle that stop the event can't keep it open, and close it
  // too when the window loses focus (a click outside the HUD window or page).
  useEffect(() => {
    if (!menu) return;
    const away = (e: Event) => {
      const own = row.current?.querySelector(`[data-group="${menu}"]`);
      if (!own?.contains(e.target as Node)) setMenu(null);
    };
    const blur = () => setMenu(null);
    document.addEventListener('pointerdown', away, true);
    document.addEventListener('touchstart', away, true);
    window.addEventListener('blur', blur);
    return () => {
      document.removeEventListener('pointerdown', away, true);
      document.removeEventListener('touchstart', away, true);
      window.removeEventListener('blur', blur);
    };
  }, [menu]);

  const toggle = (p: NonNullable<typeof panel>) => setPanel(panel === p ? null : p);
  const open = (m: MenuId) => setMenu(menu === m ? null : m);
  const close = () => setMenu(null);

  const work: Item[] = [
    { key: 'routines', label: 'ROUTINES', on: panel === 'routines', run: () => toggle('routines') },
    { key: 'plugins', label: 'PLUGINS', on: panel === 'plugins', run: () => toggle('plugins') },
    { key: 'file', label: 'FILE', on: panel === 'file' || !!file, note: file ? 'LOADED' : '', hint: file ? `File: ${file}` : 'Give JARVIS a file or folder', run: () => toggle('file') },
  ];
  const view: Item[] = [
    { key: 'look', label: 'LOOK', on: panel === 'look', note: LOOK_NAMES[look] || look.toUpperCase(), run: () => toggle('look') },
    { key: 'tidy', label: 'TIDY', note: 'CARDS', run: onTidy },
    ...(SHOW_CLEAR_VIEW ? [{ key: 'clear', label: 'CLEAR VIEW', run: onClear }] : []),
    { key: 'camera', label: 'CAMERA', on: camera.open, note: camera.open ? (camera.source || 'ON').toUpperCase() : 'OFF', run: () => send({ type: 'camera.toggle' }) },
    { key: 'max', label: maximised ? 'RESTORE' : 'MAXIMISE', on: maximised, note: maximised ? 'ON' : 'OFF', hint: maximised ? 'Restore the window size' : 'Maximise the window', run: toggleMaximise },
  ];
  const system: Item[] = [
    { key: 'setup', label: 'SETUP', on: panel === 'setup', run: () => toggle('setup') },
    { key: 'sound', label: soundOn === null ? 'ENABLE SOUND' : 'SOUND', on: !!soundOn, note: soundOn === null ? '' : soundOn ? 'ON' : 'OFF', run: onSound, keepOpen: true },
  ];
  const inWork = panel === 'routines' || panel === 'plugins' || panel === 'file';
  const inView = panel === 'look' || camera.open || maximised;

  return (
    <div ref={row} style={{ position: 'absolute', right: 48, top: 28, zIndex: 8, display: 'flex', alignItems: 'center', gap: 8 }}>
      {!connected && (
        <span style={{ paddingRight: 8, fontSize: 11, letterSpacing: '0.08em', color: 'var(--ink-muted)' }}>RECONNECTING</span>
      )}
      <Chip active={panel === 'history'} onClick={() => { close(); toggle('history'); }}>
        HISTORY
        {unread > 0 && panel !== 'history' && (
          <span aria-label={`${unread} unread`} style={{ position: 'absolute', right: -5, top: -5, minWidth: 14, height: 14, padding: '0 3px', boxSizing: 'border-box', background: 'var(--accent)', color: 'var(--ground)', fontSize: 9, lineHeight: '14px', textAlign: 'center' }}>{unread}</span>
        )}
      </Chip>
      <GroupChip id="work" title="WORK" open={menu === 'work'} active={inWork} dot={!!file && !inWork} onToggle={() => open('work')} onClose={close} items={work} />
      <GroupChip id="view" title="VIEW" open={menu === 'view'} active={inView} onToggle={() => open('view')} onClose={close} items={view} />
      <GroupChip id="system" title="SYSTEM" open={menu === 'system'} active={panel === 'setup'} onToggle={() => open('system')} onClose={close} items={system} />
      <Chip active={muted} onClick={() => send({ type: 'mic.toggle' })} label={muted ? 'Unmute the microphone' : 'Mute the microphone'}>{muted ? 'MUTED' : 'MIC'}</Chip>
    </div>
  );
}
