// Events Python sends to the HUD over /ws. Mirrors the "Backend API" section of the plan.

export type JarvisState =
  | 'initialising' | 'standby' | 'listening' | 'thinking' | 'speaking' | 'working'
  | 'report' | 'camera' | 'muted' | 'sleeping' | 'error';

export interface CardItem { label: string; value: number }

export interface ReportCard {
  id?: string;
  slot?: number;
  kind: 'bars' | 'hbars' | 'stat' | 'headline' | 'line' | 'image' | 'text';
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
  w?: number;
  h?: number;
}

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
  | { type: 'hud.report'; cards: ReportCard[]; append: boolean; say?: string | null }
  | { type: 'hud.task'; title: string; step?: string; progress: number; sources?: number; source?: string; elapsed?: number; done?: boolean }
  | { type: 'hud.media'; kind: string; open?: boolean; source?: string; [k: string]: unknown }
  | { type: 'hud.clear' }
  | { type: 'confirm.request'; id: string; question: string; timeout: number }
  | { type: 'confirm.closed'; id: string }
  | { type: 'system'; cpu: number; mem: number; net: number; disk?: number }
  | { type: 'settings'; settings: Settings }
  | { type: 'plugins'; plugins: unknown[]; errors: unknown[] }
  | { type: 'log'; source: string; level: string; text: string };

export interface HudSettings { look?: string; accent?: string; sound?: boolean; cards_from?: 'edges' | 'centre' }
export interface Settings { assistant_name?: string; user_name?: string; hud?: HudSettings; [k: string]: unknown }

export type Command =
  | { type: 'input.text'; text: string }
  | { type: 'mic.mute' } | { type: 'mic.unmute' } | { type: 'mic.toggle' }
  | { type: 'interrupt' } | { type: 'wake' } | { type: 'sleep' }
  | { type: 'ptt.down' } | { type: 'ptt.up' }
  | { type: 'camera.toggle' }
  | { type: 'hud.hold' }
  | { type: 'confirm.answer'; id: string; yes: boolean }
  | { type: 'settings.update'; patch: Partial<Settings> }
  | { type: 'plugin.enable'; id: string; enabled: boolean };
