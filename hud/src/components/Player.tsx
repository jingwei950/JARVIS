import { useEffect, useRef, useState } from 'react';
import { send } from '../api/socket';
import { useHud } from '../store';
import { CloseIcon, iconBtn } from './Panels';

// A video or picture JARVIS was asked to show ("play this video", "show me that photo").
// It stays until closed, by voice or with the ✕, and tells the engine where it is so
// "skip forward 30 seconds" and "pause" can be checked.

const fmt = (s: number) => {
  const t = Math.max(0, Math.floor(s || 0)), h = Math.floor(t / 3600), m = Math.floor((t % 3600) / 60), x = t % 60;
  return (h ? `${h}:${String(m).padStart(2, '0')}` : `${m}`) + `:${String(x).padStart(2, '0')}`;
};

export function Player() {
  const p = useHud((s) => s.player);
  const cmd = useHud((s) => s.playerCmd);
  const video = useRef<HTMLVideoElement>(null);
  const audio = useRef<HTMLAudioElement>(null);
  const [muted, setMuted] = useState(true);
  const [t, setT] = useState({ position: 0, duration: 0, paused: false });

  useEffect(() => { setMuted(p?.muted !== false); }, [p?.seq, p?.muted]);

  const report = () => {
    const v = video.current;
    if (!v || !p) return;
    const now = { position: v.currentTime, duration: Number.isFinite(v.duration) ? v.duration : 0, paused: v.paused };
    setT(now);
    send({ type: 'media.state', seq: p.seq, ...now });
  };

  // Separate sound (YouTube's audio stream) follows the picture.
  const sync = () => {
    const v = video.current, a = audio.current;
    if (!v || !a) return;
    if (Math.abs(a.currentTime - v.currentTime) > 0.3) a.currentTime = v.currentTime;
    if (v.paused && !a.paused) a.pause();
    if (!v.paused && a.paused) a.play().catch(() => undefined);
  };

  useEffect(() => {
    if (!p || p.media !== 'video') return;
    const id = window.setInterval(() => { report(); sync(); }, 500);
    return () => clearInterval(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [p?.seq]);

  useEffect(() => {
    const v = video.current;
    if (!cmd || !v) return;
    if (cmd.cmd === 'mute') setMuted(!!cmd.muted);
    if (cmd.cmd === 'pause') { if (cmd.paused) v.pause(); else v.play().catch(() => undefined); }
    if (cmd.cmd === 'seek') {
      const to = cmd.relative ? v.currentTime + (cmd.seconds || 0) : cmd.seconds || 0;
      v.currentTime = Math.max(0, Number.isFinite(v.duration) ? Math.min(v.duration, to) : to);
    }
    window.setTimeout(() => { report(); sync(); }, 120);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [cmd?.n]);

  if (!p) return null;
  const close = () => { useHud.setState({ player: null }); send({ type: 'media.closed' }); };
  const hasAudio = !!p.audio;
  const pct = t.duration ? Math.round((t.position / t.duration) * 1000) / 10 : 0;

  return (
    <div className="card in" data-card="player" style={{ position: 'absolute', left: 300, top: 104, zIndex: 4, width: 840, boxSizing: 'border-box', padding: '14px 16px', border: '1px solid rgba(143,208,255,0.75)', background: 'rgba(5,9,15,0.92)', boxShadow: 'var(--halo)', display: 'flex', flexDirection: 'column', gap: 10 }}>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12, height: 24 }}>
        <span style={{ fontSize: 11, lineHeight: '16px', fontWeight: 600, letterSpacing: '0.1em', color: 'var(--ink-label)', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
          {p.media === 'video' ? 'VIDEO' : 'PICTURE'} // {(p.title || '').toUpperCase()}
        </span>
        <button type="button" onClick={close} aria-label="Close the player" style={{ ...iconBtn, width: 32, height: 32 }}><CloseIcon /></button>
      </div>
      <div style={{ position: 'relative', height: 472, background: '#000', display: 'flex', alignItems: 'center', justifyContent: 'center', overflow: 'hidden' }}>
        {p.media === 'image'
          ? <img src={p.src} alt={p.title || 'Picture'} style={{ maxWidth: '100%', maxHeight: '100%', objectFit: 'contain' }} />
          : <video key={p.seq} ref={video} src={p.src} autoPlay playsInline muted={hasAudio || muted} onLoadedMetadata={report} onPlay={report} onPause={report} onSeeked={report}
              onEnded={report} style={{ width: '100%', height: '100%', objectFit: 'contain' }} />}
        {hasAudio && <audio key={`a${p.seq}`} ref={audio} src={p.audio} autoPlay muted={muted} />}
      </div>
      {p.media === 'video' && (
        <div style={{ display: 'flex', alignItems: 'center', gap: 12, fontSize: 11, lineHeight: '16px', letterSpacing: '0.08em', color: 'var(--ink-label)' }}>
          <button type="button" className="jv-chip" onClick={() => { const v = video.current; if (v) { if (v.paused) v.play().catch(() => undefined); else v.pause(); } }}>{t.paused ? 'PLAY' : 'PAUSE'}</button>
          <button type="button" className="jv-chip" onClick={() => setMuted((m) => !m)}>{muted ? 'SOUND OFF' : 'SOUND ON'}</button>
          <div style={{ flex: 1, height: 4, background: 'var(--track)' }} onClick={(e) => { const v = video.current; if (v && t.duration) { const r = e.currentTarget.getBoundingClientRect(); v.currentTime = ((e.clientX - r.left) / r.width) * t.duration; } }}>
            <div style={{ width: `${pct}%`, height: 4, background: 'var(--ink)' }} />
          </div>
          <span style={{ fontVariantNumeric: 'tabular-nums' }}>{fmt(t.position)} / {t.duration ? fmt(t.duration) : 'LIVE'}</span>
        </div>
      )}
    </div>
  );
}
