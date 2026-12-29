import { create } from 'zustand';
import type { Board, EngineInfo, LocalEnginesInfo, MemoryItem, Prefs, VoiceInfo, TaskItem, JarvisState, PlayerCmd, PlayerInfo, PluginInfo, ReportCard, RoutineInfo, ServerEvent, Settings, TaskInfo } from './api/types';

export interface FocusBox { label: string; box: [number, number, number, number] }  // x0 y0 x1 y1, 0..1 of the frame
export interface CameraFocus { boxes: FocusBox[]; zoom: [number, number, number, number] | null }
const NO_FOCUS: CameraFocus = { boxes: [], zoom: null };

export interface Message { who: 'You' | 'JARVIS'; text: string; at: string }

export interface HudStore {
  connected: boolean;
  state: JarvisState;
  muted: boolean;
  heard: string;           // the user's speech as it's detected
  heardFinal: boolean;
  messages: Message[];
  unread: number;
  task: TaskInfo | null;
  cards: ReportCard[];
  reportSeq: number;       // bumps on every new report so cards re-enter
  closeAfter: number | null; // this report's own auto-close time (the briefing: one minute)
  closing: boolean;
  camera: { open: boolean; source: string };
  focus: CameraFocus;      // objects JARVIS has boxed in the camera view, and where it zoomed
  file: { name: string; kind: string; detail: string; hint: string };  // the file or folder JARVIS is working on
  prefs: Prefs | null;
  voice: VoiceInfo | null;
  maximised: boolean;
  clipboard: { preview: string; chars: number };
  engine: EngineInfo | null;
  remembered: string;      // the fact just saved or forgotten, shown for a moment
  noSound: string;         // why the last reply was not heard
  engines: LocalEnginesInfo | null; // Magnitude and Hermes, run by JARVIS
  phone: { ready: boolean; url?: string; key?: string; qr?: string; expires?: number; note?: string; connected?: boolean } | null;
  memory: { items: MemoryItem[]; shared: string; vault: boolean; note: string; ready: boolean };
  tasks: { ready: boolean; items: TaskItem[]; open: string };
  board: Board | null;        // the coding agent's job, a quiz or a document review
  closedRuns: string[];       // jobs whose board was closed: their next step doesn't open it again
  wakeWord: boolean;          // asleep, and something is listening for "Hey Jarvis"
  player: PlayerInfo | null;  // a video or picture JARVIS put on the display
  playerCmd: PlayerCmd | null;
  confirm: { id: string; question: string } | null;
  system: { cpu: number; mem: number; net: number };
  settings: Settings;
  lastTool: string;
  routines: { ready: boolean; items: RoutineInfo[]; quiet: string; note: string };
  plugins: { ready: boolean; items: PluginInfo[] };
  // UI-only
  panel: 'history' | 'look' | 'routines' | 'plugins' | 'file' | 'setup' | null;
  apply: (e: ServerEvent) => void;
  setPanel: (p: HudStore['panel']) => void;
}

// Fast-changing numbers live outside React so they don't re-render the tree 30 times a second.
export const live = { level: 0, mic: 0, out: 0, db: -48 };

const clock = () => {
  const d = new Date();
  const pad = (n: number) => (n < 10 ? '0' : '') + n;
  return pad(d.getHours()) + ':' + pad(d.getMinutes());
};

export const useHud = create<HudStore>((set, get) => ({
  connected: false,
  noSound: '',
  remembered: '',
  state: 'initialising',
  muted: false,
  heard: '',
  heardFinal: false,
  messages: [],
  unread: 0,
  task: null,
  cards: [],
  reportSeq: 0,
  closeAfter: null,
  closing: false,
  camera: { open: false, source: '' },
  focus: NO_FOCUS,
  player: null,
  board: null,
  closedRuns: [],
  wakeWord: false,
  tasks: { ready: false, items: [], open: '' },
  memory: { items: [], shared: '', vault: false, note: '', ready: false },
  prefs: null,
  voice: null,
  phone: null,
  maximised: false,
  clipboard: { preview: '', chars: 0 },
  engine: null,
  engines: null,
  file: { name: '', kind: '', detail: '', hint: '' },
  playerCmd: null,
  confirm: null,
  system: { cpu: 0, mem: 0, net: 0 },
  settings: {},
  lastTool: '',
  routines: { ready: false, items: [], quiet: '', note: '' },
  plugins: { ready: false, items: [] },
  panel: null,
  setPanel: (panel) => set({ panel, unread: panel === 'history' ? 0 : get().unread }),
  apply: (e) => {
    switch (e.type) {
      case 'snapshot': {
        const s = get();
        for (const ev of Object.values(e.sticky)) s.apply(ev);
        const transcripts = (e.history.transcript || []) as Extract<ServerEvent, { type: 'transcript' }>[];
        set({
          messages: transcripts.filter((t) => t.final).slice(-50).map((t): Message => ({
            who: t.role === 'user' ? 'You' : 'JARVIS', text: t.text,
            at: new Date(t.at * 1000).toTimeString().slice(0, 5),
          })),
        });
        return;
      }
      case 'state': {
        const patch: Partial<HudStore> = { state: e.state, muted: e.muted, wakeWord: e.reason === 'wake word' };
        if (e.state === 'listening' && get().state !== 'listening') { patch.heard = ''; patch.heardFinal = false; }
        if (e.state === 'standby') { patch.heard = ''; }
        // Going to sleep puts the HUD back to its resting state: widgets and progress card go.
        const sleeping = e.state === 'sleeping' && get().state !== 'sleeping';
        if (sleeping) { patch.heard = ''; patch.task = null; }
        // SETUP's "Awake now" switch follows the state.
        const prefs = get().prefs as { wake?: { awake?: boolean } } | null;
        if (prefs?.wake && prefs.wake.awake !== (e.state !== 'sleeping')) {
          patch.prefs = { ...prefs, wake: { ...prefs.wake, awake: e.state !== 'sleeping' } } as HudStore['prefs'];
        }
        set(patch);
        if (sleeping && get().cards.length) get().apply({ type: 'hud.clear' });
        return;
      }
      case 'mic':
        set({ muted: e.muted });
        return;
      case 'audio.level':
        live.mic = e.in; live.out = e.out; live.db = e.db;
        live.level = Math.max(e.in, e.out);
        return;
      case 'transcript': {
        if (e.role === 'user') set({ heard: e.text, heardFinal: e.final });
        if (e.final) {
          const s = get();
          set({
            messages: [...s.messages, { who: e.role === 'user' ? 'You' : 'JARVIS', text: e.text, at: clock() } as Message].slice(-50),
            unread: s.panel === 'history' ? 0 : Math.min(9, s.unread + 1),
          });
        }
        return;
      }
      case 'tool.start':
        set({ lastTool: e.name });
        return;
      case 'hud.task': {
        // A new piece of work (a web search, …) clears the widgets still showing, so the progress
        // card is the only thing on screen until its results land.
        const starting = !e.done && !get().task;
        set({ task: e.done ? null : { ...e } });
        if (starting && get().cards.length) get().apply({ type: 'hud.clear' });
        return;
      }
      case 'hud.report': {
        const s = get();
        // An append to an empty HUD is a new report, so it gets its entrance; an appended card with
        // the id of one already showing (the weather, asked twice) replaces it.
        // A replacement for a card that is no longer showing (the TikTok file arriving after the
        // widgets closed) is dropped.
        if (e.if_showing && (s.closing || !s.cards.some((c) => c.id === e.if_showing))) return;
        if (e.replace_only && (s.closing || !e.cards.every((c) => c.id && s.cards.some((o) => o.id === c.id)))) return;
        const fresh = !e.append || !s.cards.length || s.closing;
        // A card with the id of one already showing takes its place (a story opened up by voice stays
        // where it is in the order); new ones go on the end.
        const byId = new Map(e.cards.filter((c) => c.id).map((c) => [c.id, c]));
        const kept = s.cards.map((c) => { const n = c.id ? byId.get(c.id) : undefined; if (n) byId.delete(c.id); return n || c; });
        const cards = fresh ? e.cards : [...kept, ...e.cards.filter((c) => !c.id || byId.has(c.id))];
        set({ cards, reportSeq: fresh ? s.reportSeq + 1 : s.reportSeq, closing: false, closeAfter: fresh ? e.close_after ?? null : s.closeAfter });
        return;
      }
      case 'hud.clear':
        if (get().cards.length) {
          set({ closing: true });
          setTimeout(() => { if (get().closing) set({ cards: [], closing: false }); }, 240);
        }
        return;
      case 'hud.close': {
        const left = get().cards.filter((c) => !c.id || !e.ids.includes(c.id));
        if (!left.length) get().apply({ type: 'hud.clear' });
        else set({ cards: left });
        return;
      }
      case 'hud.media':
        if (e.kind === 'camera') {
          // The camera fills the screen: the widgets and any open panel make way for it first.
          if (e.open && !get().camera.open) {
            if (get().cards.length) get().apply({ type: 'hud.clear' });
            set({ panel: null });
          }
          set({ camera: { open: !!e.open, source: String(e.source || '') }, ...(e.open ? {} : { focus: NO_FOCUS }) });
        }
        if (e.kind === 'focus') {
          // Boxes on objects in the camera view ("highlight the pumpkin"); an empty list clears them.
          const boxes = Array.isArray(e.boxes) ? (e.boxes as FocusBox[]).filter((b) => Array.isArray(b.box) && b.box.length === 4) : [];
          const zoom = Array.isArray(e.zoom) && e.zoom.length === 4 ? (e.zoom as CameraFocus['zoom']) : null;
          set({ focus: { boxes, zoom } });
        }
        if (e.kind === 'player') {
          if (e.cmd) set({ playerCmd: { ...(e as unknown as PlayerCmd), n: (get().playerCmd?.n || 0) + 1 } });
          else if (e.open) set({ player: e as unknown as PlayerInfo, playerCmd: null });
          else set({ player: null });
        }
        return;
      case 'confirm.request':
        set({ confirm: { id: e.id, question: e.question } });
        return;
      case 'confirm.closed':
        if (get().confirm?.id === e.id) set({ confirm: null });
        return;
      case 'system':
        set({ system: { cpu: e.cpu, mem: e.mem, net: e.net } });
        return;
      case 'settings':
        set({ settings: e.settings });
        return;
      case 'hud.board': {
        const cur = get().board;
        const job = e.claude || e.hermes || e.code;
        if (!e.kind && e.run) set({ closedRuns: [...get().closedRuns, e.run].slice(-20) });
        // A closed board stays closed, unless Hermes is waiting for a yes or no.
        if (job?.run && get().closedRuns.includes(job.run) && !e.hermes?.approval) return;
        if (!e.kind) { if (!e.closed || cur?.kind === e.closed) set({ board: null }); return; }
        if (e.kind === 'code' && e.code) set({ board: { kind: 'code', code: e.code } });
        if (e.kind === 'quiz' && e.quiz) set({ board: { kind: 'quiz', quiz: e.quiz } });
        if (e.kind === 'review' && e.review) set({ board: { kind: 'review', review: e.review } });
        if (e.kind === 'claude' && e.claude) set({ board: { kind: 'claude', claude: e.claude } });
        if (e.kind === 'hermes' && e.hermes) set({ board: { kind: 'hermes', hermes: e.hermes } });
        return;
      }
      case 'prefs': {
        const { type: _t, ...p } = e;
        void _t;
        set({ prefs: p });
        return;
      }
      case 'voice': {
        const { type: _v, ...v } = e;
        void _v;
        set({ voice: v });
        return;
      }
      case 'phone': {
        const { type: _p, ...ph } = e;
        void _p;
        set({ phone: ph });
        return;
      }
      case 'engine': {
        const { type: _e, ...en } = e;
        void _e;
        set({ engine: en });
        return;
      }
      case 'log': {
        if (e.text.startsWith('MEMORY: ')) {
          const remembered = e.text.slice(8);
          set({ remembered });
          setTimeout(() => { if (get().remembered === remembered) set({ remembered: '' }); }, 6000);
          return;
        }
        if (!e.text.startsWith('ERR: No sound')) return;
        const noSound = e.text.slice(5);
        set({ noSound });
        setTimeout(() => { if (get().noSound === noSound) set({ noSound: '' }); }, 15000);
        return;
      }
      case 'engines': {
        const { type: _l, ...en } = e;
        void _l;
        set({ engines: en });
        return;
      }
      case 'clipboard':
        set({ clipboard: { preview: e.preview, chars: e.chars } });
        return;
      case 'window':
        set({ maximised: e.maximised });
        return;
      case 'phone.connected': {
        const ph = get().phone;
        if (ph) set({ phone: { ...ph, connected: true } });
        return;
      }
      case 'memory':
        set({ memory: { items: e.items || [], shared: e.shared || '', vault: !!e.vault, note: e.note || '', ready: true } });
        return;
      case 'tasks':
        set({ tasks: { ready: e.ready, items: e.items || [], open: e.open || '' } });
        return;
      case 'file':
        set({ file: { name: e.name || '', kind: e.kind || '', detail: e.detail || '', hint: e.hint || '' } });
        return;
      case 'routines':
        set({ routines: { ready: e.ready, items: e.items || [], quiet: e.quiet || '', note: e.note || '' } });
        return;
      case 'plugins':
        set({ plugins: { ready: e.ready !== false, items: e.plugins || [] } });
        return;
      default:
        return;
    }
  },
}));
