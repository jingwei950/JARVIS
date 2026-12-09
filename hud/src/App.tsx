import { useEffect, useRef, useState } from 'react';
import { send } from './api/socket';
import { useHud } from './store';
import { Reticle } from './reticle/Reticle';
import { ChipRow } from './components/ChipRow';
import { BottomLine } from './components/BottomLine';
import { CameraBackdrop, CameraCard, ConfirmBanner, HistoryPanel, LookMenu } from './components/Panels';
import { PluginsPanel, RoutinesPanel } from './components/ManagePanels';
import { MOTION, ReportLayer, type ReportHandle, TaskCard } from './components/Report';
import { Player } from './components/Player';
import { FilePanel } from './components/FilePanel';
import { BoardPanel } from './components/Board';
import { AgentsLayer } from './components/Agents';
import { CrewLayer } from './components/Crew';
import { SetupPanel } from './components/SetupPanel';
import { ClipboardBar } from './components/ClipboardBar';
import { play, setSoundEnabled, unlockSound } from './lib/sound';
import { setAccent } from './theme/tokens';

/** The HUD is drawn on a 1440 x 900 stage and scaled to fit the window. */
function useStageScale(): number {
  const fit = () => Math.min(window.innerWidth / 1440, window.innerHeight / 900);
  const [scale, setScale] = useState(fit);
  useEffect(() => {
    const on = () => setScale(fit());
    window.addEventListener('resize', on);
    return () => window.removeEventListener('resize', on);
  }, []);
  return scale;
}

/** Keyboard: F4 mute, Esc interrupt, Ctrl+Space push-to-talk while the window has focus. */
function useKeys() {
  useEffect(() => {
    let ptt = false;
    const down = (e: KeyboardEvent) => {
      if (e.key === 'F4') { e.preventDefault(); send({ type: 'mic.toggle' }); }
      else if (e.key === 'Escape') { send({ type: 'interrupt' }); useHud.getState().setPanel(null); }
      else if (e.code === 'Space' && e.ctrlKey && !ptt) { e.preventDefault(); ptt = true; send({ type: 'ptt.down' }); }
    };
    const up = (e: KeyboardEvent) => {
      if (ptt && (e.code === 'Space' || e.key === 'Control')) { ptt = false; send({ type: 'ptt.up' }); }
    };
    window.addEventListener('keydown', down);
    window.addEventListener('keyup', up);
    return () => { window.removeEventListener('keydown', down); window.removeEventListener('keyup', up); };
  }, []);
}

export default function App() {
  const scale = useStageScale();
  useKeys();
  const panel = useHud((s) => s.panel);
  const hud = useHud((s) => s.settings.hud) || {};
  const state = useHud((s) => s.state);
  const cameraOpen = useHud((s) => s.camera.open);
  const report = useRef<ReportHandle>(null);
  const [audioReady, setAudioReady] = useState(false);
  const soundOn = audioReady ? !!hud.sound : null;

  useEffect(() => { setAccent(hud.accent || '#FF3D6E'); }, [hud.accent]);
  useEffect(() => { setSoundEnabled(audioReady && !!hud.sound); }, [audioReady, hud.sound]);
  useEffect(() => { if (state === 'listening') play('listen'); }, [state]);

  const toggleSound = async () => {
    if (!audioReady) {
      const ok = await unlockSound();
      setAudioReady(ok);
      if (ok) { send({ type: 'settings.update', patch: { hud: { ...hud, sound: true } } }); setSoundEnabled(true); play('done'); }
      return;
    }
    send({ type: 'settings.update', patch: { hud: { ...hud, sound: !hud.sound } } });
  };

  const motion = { ...MOTION, from: hud.cards_from === 'centre' ? 'centre' as const : 'edges' as const };

  return (
    <div style={{ position: 'fixed', inset: 0, background: 'var(--ground)', overflow: 'hidden' }}>
      <div
        className="jv-screen"
        style={{
          position: 'absolute', left: '50%', top: '50%', width: 1440, height: 900, marginLeft: -720, marginTop: -450,
          transform: `scale(${scale})`, transformOrigin: '50% 50%', color: 'var(--ink)', fontFamily: 'var(--font-mono)',
          ...(cameraOpen ? { background: 'var(--ground)' } : {}),
        }}
      >
        {/* The live camera sits under the reticle, whose dark canvas then blends in as light only */}
        <CameraBackdrop />
        <Reticle scale={scale} />
        <h1 style={{ position: 'absolute', width: 1, height: 1, margin: 0, overflow: 'hidden', clipPath: 'inset(50%)', whiteSpace: 'nowrap' }}>JARVIS HUD</h1>
        <ChipRow soundOn={soundOn} onSound={toggleSound} onTidy={() => report.current?.tidy()} onClear={() => { send({ type: 'interrupt' }); useHud.getState().apply({ type: 'hud.clear' }); useHud.getState().setPanel(null); }} />
        <TaskCard />
        <Player />
        <BoardPanel />
        <AgentsLayer />
        <CrewLayer />
        <ClipboardBar />
        <ReportLayer ref={report} motion={motion} />
        <CameraCard />
        {panel === 'history' && <HistoryPanel />}
        {panel === 'look' && <LookMenu />}
        {panel === 'routines' && <RoutinesPanel />}
        {panel === 'file' && <FilePanel />}
        {panel === 'setup' && <SetupPanel />}
        {panel === 'plugins' && <PluginsPanel />}
        <ConfirmBanner />
        <BottomLine />
      </div>
    </div>
  );
}
