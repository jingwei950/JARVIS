import { create } from 'zustand';
import type { JarvisState, PlayerCmd, PlayerInfo, PluginInfo, ReportCard, RoutineInfo, ServerEvent, Settings, TaskInfo } from './api/types';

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
  closing: boolean;
  camera: { open: boolean; source: string };
  player: PlayerInfo | null;  // a video or picture JARVIS put on the display
  playerCmd: PlayerCmd | null;
  confirm: { id: string; question: string } | null;
  system: { cpu: number; mem: number; net: number };
  settings: Settings;
  lastTool: string;
  routines: { ready: boolean; items: RoutineInfo[]; quiet: string; note: string };
  plugins: { ready: boolean; items: PluginInfo[] };
  // UI-only
  panel: 'history' | 'look' | 'routines' | 'plugins' | null;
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
  state: 'initialising',
  muted: false,
  heard: '',
  heardFinal: false,
  messages: [],
  unread: 0,
  task: null,
  cards: [],
  reportSeq: 0,
  closing: false,
  camera: { open: false, source: '' },
  player: null,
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
        const patch: Partial<HudStore> = { state: e.state, muted: e.muted };
        if (e.state === 'listening' && get().state !== 'listening') { patch.heard = ''; patch.heardFinal = false; }
        if (e.state === 'standby') { patch.heard = ''; }
        set(patch);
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
      case 'hud.task':
        set({ task: e.done ? null : { ...e } });
        return;
      case 'hud.report': {
        const s = get();
        // An append to an empty HUD is a new report, so it gets its entrance; an appended card with
        // the id of one already showing (the weather, asked twice) replaces it.
        const fresh = !e.append || !s.cards.length || s.closing;
        const ids = new Set(e.cards.map((c) => c.id).filter(Boolean));
        const cards = fresh ? e.cards : [...s.cards.filter((c) => !c.id || !ids.has(c.id)), ...e.cards];
        set({ cards, reportSeq: fresh ? s.reportSeq + 1 : s.reportSeq, closing: false });
        return;
      }
      case 'hud.clear':
        if (get().cards.length) {
          set({ closing: true });
          setTimeout(() => { if (get().closing) set({ cards: [], closing: false }); }, 240);
        }
        return;
      case 'hud.media':
        if (e.kind === 'camera') set({ camera: { open: !!e.open, source: String(e.source || '') } });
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
