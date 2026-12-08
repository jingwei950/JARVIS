// Short synthesised tones from the design board. Off until the user turns sound on.
// Kinds: rise (report opens), pop (each card: thud then a ping a semitone higher per card),
// done (two-note chime), clear (falling tone), listen, card, drop, dock.

let ac: AudioContext | null = null;
let enabled = false;

export function soundReady(): boolean {
  return !!ac && ac.state === 'running';
}

export async function unlockSound(): Promise<boolean> {
  try {
    if (!ac) {
      const AC = window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
      ac = AC ? new AC() : null;
    }
    if (ac && ac.state !== 'running') await ac.resume();
  } catch {
    return false;
  }
  return soundReady();
}

export function setSoundEnabled(on: boolean): void {
  enabled = on;
}

export function play(kind: string, k = 0, cardSpeed = 550): void {
  if (!enabled || !ac || ac.state !== 'running') return;
  const ctx = ac;
  try {
    const t = ctx.currentTime, out = ctx.createGain();
    out.gain.value = 0.16;
    out.connect(ctx.destination);
    const tone = (f0: number, f1: number, dur: number, type: OscillatorType, vol: number, delay = 0) => {
      const o = ctx.createOscillator(), g = ctx.createGain(), st = t + delay;
      o.type = type;
      o.frequency.setValueAtTime(f0, st);
      o.frequency.exponentialRampToValueAtTime(f1, st + dur);
      g.gain.setValueAtTime(0.0001, st);
      g.gain.exponentialRampToValueAtTime(vol, st + 0.01);
      g.gain.exponentialRampToValueAtTime(0.0001, st + dur);
      o.connect(g); g.connect(out);
      o.start(st); o.stop(st + dur + 0.03);
    };
    const hiss = (f0: number, f1: number, dur: number, vol: number, delay = 0) => {
      const n = Math.floor(ctx.sampleRate * dur), buf = ctx.createBuffer(1, n, ctx.sampleRate), d = buf.getChannelData(0), st = t + delay;
      for (let i = 0; i < n; i++) d[i] = (Math.random() * 2 - 1) * (1 - i / n);
      const src = ctx.createBufferSource(), f = ctx.createBiquadFilter(), g = ctx.createGain();
      src.buffer = buf; f.type = 'bandpass'; f.Q.value = 1.2;
      f.frequency.setValueAtTime(f0, st); f.frequency.exponentialRampToValueAtTime(f1, st + dur * 0.9);
      g.gain.value = vol;
      src.connect(f); f.connect(g); g.connect(out);
      src.start(st);
    };
    if (kind === 'pop') {
      const f = 520 * Math.pow(1.06, k), at = cardSpeed * 0.00085;
      tone(190, 110, 0.07, 'sine', 0.4);
      tone(f * 1.6, f, 0.09, 'sine', 0.8, at); tone(f * 3.2, f * 2.4, 0.04, 'triangle', 0.25, at);
    } else if (kind === 'rise') hiss(500, 2400, 0.5, 0.2);
    else if (kind === 'drop') tone(420, 300, 0.06, 'sine', 0.35);
    else if (kind === 'listen') tone(660, 880, 0.12, 'sine', 0.6);
    else if (kind === 'card') tone(300, 600, 0.14, 'triangle', 0.4);
    else if (kind === 'done') { tone(784, 784, 0.16, 'sine', 0.6); tone(1175, 1175, 0.3, 'sine', 0.5, 0.12); }
    else if (kind === 'clear') tone(700, 300, 0.18, 'sine', 0.5);
    else if (kind === 'dock') hiss(300, 2600, 0.4, 0.5);
  } catch {
    /* sound is optional */
  }
}
