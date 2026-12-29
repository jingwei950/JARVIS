// Events Python sends to the HUD over /ws. Mirrors the "Backend API" section of the plan.

export type JarvisState =
  | 'initialising' | 'standby' | 'listening' | 'thinking' | 'speaking' | 'working'
  | 'report' | 'camera' | 'muted' | 'sleeping' | 'error';

export interface CardItem { label: string; value: number }

export interface Article {
  url: string;
  title?: string;
  source?: string;
  published?: string;
  image?: string;
  paragraphs: string[];    // "## " starts a subheading
  error?: string;
  via?: string;            // set when its own page couldn't be read: the outlet it was meant to come from
  via_url?: string;
  related?: boolean;       // via + related: another outlet's report on the same subject, not the same story
  summary?: boolean;       // via + summary: from a grounded search, no outlet could be read
}

export interface ReportCard {
  id?: string;
  slot?: number;
  kind: 'bars' | 'hbars' | 'stat' | 'headline' | 'line' | 'image' | 'text' | 'news' | 'weather' | 'video' | 'home';
  label: string;
  title?: string;
  value?: string;
  body?: string;
  items?: CardItem[];
  peak?: string;
  max?: number;
  points?: number[];
  ticks?: string[];
  src?: string;
  file?: boolean;          // video: src is a local file for the HUD's own player
  url?: string;
  source?: string;
  n?: number;              // news and web results: its number on screen ("the second one")
  expanded?: boolean;      // opened up by voice to show the whole article
  loading?: boolean;       // expanded, the article still being read
  article?: Article;
  lines?: string[];
  days?: { label: string; lo: number; hi: number; sky?: string }[];
  w?: number;
  h?: number;
  // home widgets (Chu Lai devices): see components/HomeCard.tsx
  device?: string;
  room?: string;
  name?: string;
  power?: boolean | null;
  state?: 'on' | 'off' | 'problem' | 'unknown';
  big?: string;
  caption?: string[];
  rows?: string[][];
  meter?: HomeMeter;
  meter2?: HomeMeter;
  steps?: { options: string[]; value: string };
  note?: string;
  tag?: string;
  target?: number;
}

export interface HomeMeter { type: 'track' | 'dashes' | 'blocks'; min: number; max: number; value: number; mark?: number | null; ticks?: string[] }

export interface TaskInfo {
  title: string;
  step?: string;
  progress: number;
  sources?: number;
  source?: string;
  elapsed?: number;
  done?: boolean;
}

export type ServerEvent =
  | { type: 'snapshot'; sticky: Record<string, ServerEvent>; history: Record<string, ServerEvent[]> }
  | { type: 'state'; state: JarvisState; reason?: string; muted: boolean; asleep: boolean }
  | { type: 'mic'; muted: boolean }
  | { type: 'audio.level'; in: number; out: number; db: number }
  | { type: 'transcript'; role: 'user' | 'jarvis'; text: string; final: boolean; at: number }
  | { type: 'tool.start'; name: string; args: string }
  | { type: 'tool.end'; name: string; status: string; line: string }
  | { type: 'hud.report'; cards: ReportCard[]; append: boolean; say?: string | null; close_after?: number; replace_only?: boolean; if_showing?: string }
  | { type: 'hud.task'; title: string; step?: string; progress: number; sources?: number; source?: string; elapsed?: number; done?: boolean }
  | { type: 'hud.media'; kind: string; open?: boolean; source?: string; [k: string]: unknown }
  | { type: 'hud.clear' }
  | { type: 'hud.close'; ids: string[] }
  | { type: 'hud.board'; kind: '' | 'code' | 'quiz' | 'review' | 'claude' | 'hermes'; closed?: string; run?: string; code?: CodeJob; quiz?: QuizInfo; review?: ReviewInfo; claude?: ClaudeJob; hermes?: HermesJob }
  | { type: 'prefs' } & Prefs
  | { type: 'voice' } & VoiceInfo
  | { type: 'phone'; ready: boolean; url?: string; key?: string; qr?: string; expires?: number; note?: string }
  | { type: 'phone.connected' }
  | { type: 'engine' } & EngineInfo
  | { type: 'engines' } & LocalEnginesInfo
  | { type: 'clipboard'; preview: string; chars: number }
  | { type: 'window'; native: boolean; maximised: boolean }
  | { type: 'memory'; items: MemoryItem[]; shared: string; vault?: boolean; note: string }
  | { type: 'tasks'; ready: boolean; items: TaskItem[]; open: string }
  | { type: 'file'; name: string; kind: string; detail: string; hint: string }
  | { type: 'confirm.request'; id: string; question: string; timeout: number }
  | { type: 'confirm.closed'; id: string }
  | { type: 'system'; cpu: number; mem: number; net: number; disk?: number }
  | { type: 'settings'; settings: Settings }
  | { type: 'plugins'; plugins: PluginInfo[]; errors: unknown[]; ready?: boolean }
  | { type: 'routines'; ready: boolean; items: RoutineInfo[]; quiet: string; note?: string }
  | { type: 'log'; source: string; level: string; text: string };

export interface RoutineInfo {
  id: string; name: string; enabled: boolean; when: string; kind: string; system: boolean;
  text: string; last_run: number; runs: number; next: number; last_result: string;
}

export interface PluginField { key: string; label: string; type?: string; placeholder?: string; value?: unknown; set?: boolean }
export interface PluginInfo {
  id: string; title: string; description: string; valid: boolean; error: string; enabled: boolean; note?: string;
  settings: { namespace: string; title: string; fields: PluginField[]; action: string | null } | null;
}

export interface HudSettings { look?: string; accent?: string; sound?: boolean; cards_from?: 'edges' | 'centre' }
export interface Settings { assistant_name?: string; user_name?: string; hud?: HudSettings; [k: string]: unknown }

export type Command =
  | { type: 'input.text'; text: string }
  | { type: 'mic.mute' } | { type: 'mic.unmute' } | { type: 'mic.toggle' }
  | { type: 'interrupt' } | { type: 'wake' } | { type: 'sleep' }
  | { type: 'ptt.down' } | { type: 'ptt.up' }
  | { type: 'camera.toggle' } | { type: 'camera.select'; name: string }
  | { type: 'hud.hold' }
  | { type: 'hud.shown'; ids: string[]; more: number }
  | { type: 'board.closed'; kind: string; run: string }
  | { type: 'hud.open'; id: string }
  | { type: 'hud.collapse'; id: string }
  | { type: 'home.change'; room?: string; kind?: string; device?: string; power?: boolean; target?: number }
  | { type: 'media.state'; seq: number; position: number; duration: number; paused: boolean }
  | { type: 'media.closed' }
  | { type: 'voice.refresh'; refresh?: boolean } | { type: 'voice.test'; what: 'input' | 'output'; device: string }
  | { type: 'voice.volume'; value: number; device: string }
  | { type: 'voice.set'; assistant_name?: string; user_name?: string; voice?: string; language?: string; input?: string; output?: string }
  | { type: 'engine.refresh' } | { type: 'engine.install'; sid: string }
  | { type: 'engine.test'; sid: string; values: Record<string, string>; what?: 'probe' | 'list' }
  | { type: 'engine.save'; mode: string; gemini_key?: string; pipeline: Record<string, string>; sidecar: string; sidecar_first?: boolean; sidecar_policy?: string; coding: string; creds: Record<string, Record<string, string>> }
  | { type: 'clipboard.action'; action: string }
  | { type: 'phone.pair' } | { type: 'window.maximise' }
  | { type: 'prefs.refresh' } | { type: 'pref.set'; key: string; value: boolean }
  | { type: 'memory.refresh' } | { type: 'memory.forget'; category: string; key: string }
  | { type: 'tasks.refresh' } | { type: 'task.open' | 'task.cancel'; id: string }
  | { type: 'quiz.answer'; given: string } | { type: 'quiz.next' } | { type: 'quiz.close' } | { type: 'claude.cancel' }
  | { type: 'hermes.cancel' } | { type: 'hermes.approve'; yes: boolean }
  | { type: 'engines.refresh' | 'engines.setup' | 'engines.cancel' | 'engines.off' } | { type: 'engines.use'; id: string; role: LocalRole }
  | { type: 'engines.clear'; role: LocalRole } | { type: 'engines.keep'; size: number } | { type: 'engines.context'; id: string } | { type: 'engines.reset' }
  | { type: 'engines.effort'; role: LocalRole; effort: string }
  | { type: 'file.pick'; folder: boolean } | { type: 'file.clear' }
  | { type: 'confirm.answer'; id: string; yes: boolean }
  | { type: 'settings.update'; patch: Partial<Settings> }
  | { type: 'plugin.enable'; id: string; enabled: boolean }
  | { type: 'plugins.refresh' } | { type: 'routines.refresh' }
  | { type: 'plugin.config' | 'plugin.test'; namespace: string; values: Record<string, unknown> }
  | { type: 'routine.toggle'; id: string; enabled: boolean }
  | { type: 'routine.run' | 'routine.remove'; id: string }
  | { type: 'routines.quiet'; between: string };

export interface PlayerInfo { open: boolean; media: 'video' | 'image'; src: string; audio?: string; title?: string; muted?: boolean; seq: number }
export interface PlayerCmd { n: number; cmd: 'mute' | 'seek' | 'pause'; muted?: boolean; seconds?: number; relative?: boolean; paused?: boolean }

export interface CodeJob {
  run?: string;
  title: string; status: string; phases: string[]; finished: boolean; seconds: number; request: string; summary: string;
  files: { path: string; state: string; new: boolean; what: string }[]; steps: { t: number; msg: string }[];
}
export interface QuizInfo {
  topic: string; i: number; total: number; question: string; options: string[];
  result: { correct: boolean | null; answer: string; note: string; given: string } | null;
}
export interface ReviewInfo {
  title: string; summary: string; unclear: string[];
  findings: { heading: string; detail: string; severity: string; quote: string; suggestion: string }[];
}
/** Claude thinking a job through (lviii/actions/ask_claude.py): its steps and its answer as it streams. */
export interface ClaudeJob {
  run?: string;
  title: string; status: string; finished: boolean; seconds: number; brief: string; camera: boolean; text: string;
  steps: { t: number; msg: string }[];
}
/** Hermes doing a long job (lviii/actions/ask_hermes.py). A command it rates as risky waits in `approval`. */
export interface HermesJob extends ClaudeJob { approval: { command: string; why: string } | null }
export type Board = { kind: 'code'; code: CodeJob } | { kind: 'quiz'; quiz: QuizInfo } | { kind: 'review'; review: ReviewInfo } | { kind: 'claude'; claude: ClaudeJob } | { kind: 'hermes'; hermes: HermesJob };
export interface TaskItem {
  id: string; title: string; status: string; agent: string; created: number; minutes: number; budget: number; rounds: number; active: boolean;
  result?: string; report?: string; error?: string; events?: string[];
}
export interface MemoryItem { category: string; key: string; value: string; updated: string }
export interface Prefs {
  note?: string; window?: boolean; wake?: { ready: boolean; enabled: boolean; awake: boolean };
  ptt?: boolean; ptt_key?: string; proactive?: boolean; brief?: boolean; autostart?: boolean;
}
export interface VoiceInfo {
  assistant_name: string; user_name: string; voice: string; voices: string[]; input: string; output: string;
  language?: string; languages?: { id: string; label: string }[];
  volume?: number | null; inputs: string[]; outputs: string[]; note: string; test: { what: string; ok: boolean; verdict: string; level?: number } | null;
}
export interface ProviderField { key: string; label: string; kind: string; choices: string[]; labels?: string[]; required: boolean; hint: string; advanced: boolean; value?: string; set?: boolean }
export interface Service { sid: string; label: string; note: string; local: boolean | null; available: boolean; requires: string[]; install: string; fields: ProviderField[] }
/** Magnitude and Hermes, run by JARVIS (jarvis/engines/local.py). */
export interface LocalStep { id: string; name: string; what: string; state: 'todo' | 'doing' | 'done' | 'failed'; detail: string; pct: number | null }
export interface LocalModel {
  id: string; name: string; quant: string; license: string; size: number; card: number; ram: number; smart: number | null; fits: boolean; checking: boolean;
  where: '' | 'gpu' | 'ram' | 'ssd'; tps: number | null; context: number; installed: boolean; loaded: boolean; from_ollama: boolean; room: boolean; best: boolean;
}
/** TALKING answers the voice and small side work, BRAIN does Hermes's long jobs. They can be one model. */
export type LocalRole = 'talking' | 'brain';
export interface LocalThinking { options: string[]; default: string; using: string; note: string }
/** A model that JARVIS gave less context, because it was just short of graphics memory. */
export interface ModelContext { id: string; name: string; size: number }
export interface ModelLoading { id: string; name: string; stage: string; pct: number | null }
export interface LocalEnginesInfo {
  supported: boolean; enabled: boolean; busy: boolean; switching: boolean; blocked: boolean; retry: boolean; tight: string; contexts: ModelContext[]; own: string[]; unreserved: string; loaded: { name: string; where: string; other: string } | null; keep_free: { options: number[]; using: number; own: string }; loading: ModelLoading | null; model: string; brain: string; brain_chosen: boolean; thinking: Record<LocalRole, LocalThinking>; models: LocalModel[]; note: string; steps: LocalStep[];
}
export interface EngineInfo {
  mode: string; gemini_key: boolean; pipeline: Record<string, string>; sidecar: string; sidecar_first: boolean; sidecar_policy?: string; coding: string;
  services: Record<'stt' | 'llm' | 'tts', Service[]>; note: string; test: { sid: string; ok: boolean; msg: string; items?: string[] } | null;
}
