import { useEffect, useRef, useState } from 'react';
import { live, useHud } from '../store';
import type { JarvisState } from '../api/types';
import { ReticleEngine, type Look, type Vis, LOOKS } from './engine';

export function visFor(state: JarvisState, reportSpeaking: boolean): Vis {
  switch (state) {
    case 'listening': return 'listening';
    case 'thinking': case 'working': return 'thinking';
    case 'speaking': return 'speaking';
    case 'report': return reportSpeaking ? 'speaking' : 'rest';
    case 'camera': return 'rest';
    case 'muted': return 'muted';
    case 'sleeping': return 'sleeping';
    // Connected and waiting: the flat reticle with a slow wobble (the "Idle" board in
    // ReticleStates). The opened-up rig is only for starting up or a lost connection.
    case 'standby': return 'rest';
    default: return 'idle';
  }
}

export function Reticle({ scale }: { scale: number }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const engine = useRef<ReticleEngine | null>(null);
  const [noGL, setNoGL] = useState(false);
  const state = useHud((s) => s.state);
  const hasCards = useHud((s) => s.cards.length > 0);
  const task = useHud((s) => s.task);
  const camera = useHud((s) => s.camera.open || !!s.player);
  const cameraLive = useHud((s) => s.camera.open);
  const settings = useHud((s) => s.settings);
  const focus = useHud((s) => s.crew.items.find((c) => c.id === s.crew.view));
  const agentsDock = useHud((s) => {
    const v = s.crew.view;
    const f = s.crew.items.find((c) => c.id === v);
    if (v === 'new' || (f && f.role !== 'coding')) return true;     // an agent's own view fills the screen
    const board = (s.agents.open && !v) || f?.role === 'coding';
    return board && (s.agentsLayout || s.settings.hud?.agents_layout) === 'lanes';
  });

  useEffect(() => {
    if (!canvas.current) return;
    const e = new ReticleEngine(canvas.current, (window.devicePixelRatio || 1) * scale);
    if (!e.ok) { setNoGL(true); return; }
    engine.current = e;
    // Feed the live voice level every frame without going through React.
    let raf = 0;
    const feed = () => { e.set({ level: live.level }); raf = requestAnimationFrame(feed); };
    raf = requestAnimationFrame(feed);
    return () => { cancelAnimationFrame(raf); e.dispose(); engine.current = null; };
    // The engine is created once; scale changes are handled below.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    engine.current?.setPixelRatio((window.devicePixelRatio || 1) * scale);
  }, [scale]);

  useEffect(() => {
    const hud = settings.hud || {};
    const look = (LOOKS as string[]).includes(hud.look || '') ? (hud.look as Look) : 'reticle';
    engine.current?.set({
      vis: visFor(state, state === 'speaking'),
      dock: agentsDock || hasCards || !!task || camera || state === 'working' || state === 'report' || state === 'camera',
      accent: focus?.color || hud.accent || '#FF3D6E',
      word: (focus?.name || settings.assistant_name || 'JARVIS').toUpperCase(),
      look,
      plain: cameraLive,
    });
  }, [state, hasCards, task, camera, cameraLive, settings, agentsDock, focus]);

  return (
    <>
      <canvas
        ref={canvas}
        role="img"
        aria-label="The JARVIS centre visual: it rests as a flat reticle, comes alive when you talk, and docks at the bottom right while a report or the camera is showing"
        style={{ position: 'absolute', left: 0, top: 0, width: 1440, height: 900, display: 'block', pointerEvents: 'none', mixBlendMode: cameraLive ? 'screen' : 'normal' }}
      />
      {noGL && (
        <div style={{ position: 'absolute', left: 500, top: 400, width: 440, textAlign: 'center', fontSize: 13, lineHeight: '20px', color: 'var(--ink-label)' }}>
          The centre visual needs WebGL, which is turned off here. Turn on hardware acceleration and reload.
        </div>
      )}
    </>
  );
}
