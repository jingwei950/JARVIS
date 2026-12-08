// Design tokens from the JARVIS HUD design system (tokens.json), as CSS variables.
import tokens from './tokens.json';

type Tok = { name: string; value: string };

const groups: Tok[][] = [
  tokens.color.tokens as Tok[],
  tokens.spacing.tokens as Tok[],
  tokens.radius.tokens as Tok[],
  tokens.shadow.tokens as Tok[],
  tokens.timing.tokens as Tok[],
];

export const ACCENTS = {
  pink: tokens.color.tokens.find((t) => t.name === 'accent')!.value,
  blue: tokens.color.tokens.find((t) => t.name === 'accent-blue')!.value,
  amber: tokens.color.tokens.find((t) => t.name === 'accent-amber')!.value,
};

export function applyTokens(root: HTMLElement = document.documentElement): void {
  for (const group of groups) for (const t of group) root.style.setProperty(`--${t.name}`, t.value);
  const f = tokens.type.families as Record<string, string>;
  root.style.setProperty('--font-mono', f.mono);
  root.style.setProperty('--font-display', f.display);
  root.style.setProperty('--font-wordmark', f.wordmark);
}

export function setAccent(hex: string, root: HTMLElement = document.documentElement): void {
  if (!/^#[0-9a-fA-F]{6}$/.test(hex)) return;
  const n = parseInt(hex.slice(1), 16);
  const rgb = `${n >> 16},${(n >> 8) & 255},${n & 255}`;
  root.style.setProperty('--accent', hex);
  root.style.setProperty('--edge-glow', `inset 0 0 150px 26px rgba(${rgb},0.55), inset 0 0 46px 4px rgba(${rgb},0.5)`);
}
