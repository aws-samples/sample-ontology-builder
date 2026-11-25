import { useEffect, useState } from 'react';

/**
 * The screen's theme (styles/tokens.css, html[data-theme]): the person's choice kept in the
 * browser, or the system's ("system", the default), followed as it changes. public/
 * theme-boot.js sets it before the first paint; this keeps it after.
 */
export type ThemeChoice = 'system' | 'light' | 'dark';
export type Theme = 'light' | 'dark';

const KEY = 'knoria:theme';
const listeners = new Set<() => void>();
// Raised when the tokens themselves change under the same theme (a style sheet hot-swapped
// in development): what is drawn from them reads them again.
let epoch = 0;

/** What tokens read for drawing are kept under: the theme, and the style sheets' turn. */
export function tokenKey(): string {
  const theme =
    typeof document === 'undefined' ? '' : (document.documentElement.dataset.theme ?? '');
  return `${theme}:${epoch}`;
}

function systemTheme(): Theme {
  return typeof window !== 'undefined' &&
    window.matchMedia?.('(prefers-color-scheme: light)').matches
    ? 'light'
    : 'dark';
}

export function themeChoice(): ThemeChoice {
  try {
    const kept = localStorage.getItem(KEY);
    return kept === 'light' || kept === 'dark' ? kept : 'system';
  } catch {
    return 'system';
  }
}

export function themeOf(choice: ThemeChoice): Theme {
  return choice === 'system' ? systemTheme() : choice;
}

function apply(theme: Theme) {
  const root = document.documentElement;
  if (root.dataset.theme !== theme) root.dataset.theme = theme;
  // The browser's own chrome in the ground's colour.
  const ground = getComputedStyle(root).getPropertyValue('--bg').trim();
  document.querySelector('meta[name="theme-color"]')?.setAttribute('content', ground);
  listeners.forEach((listener) => listener());
}

export function setTheme(choice: ThemeChoice) {
  try {
    if (choice === 'system') localStorage.removeItem(KEY);
    else localStorage.setItem(KEY, choice);
  } catch {
    /* no storage: this page only */
  }
  apply(themeOf(choice));
}

/** Follows the system's theme while the person has chosen none. Once, at start. */
export function startTheme() {
  apply(themeOf(themeChoice()));
  window.matchMedia?.('(prefers-color-scheme: light)').addEventListener?.('change', () => {
    if (themeChoice() === 'system') apply(systemTheme());
  });
}

/** The theme as it is, the choice, and the key its tokens are read under (`key`, for what
 * draws them): re-read whenever any changes. */
export function useTheme(): { theme: Theme; choice: ThemeChoice; key: string } {
  const read = () => ({
    theme: (document.documentElement.dataset.theme as Theme) ?? themeOf(themeChoice()),
    choice: themeChoice(),
    key: tokenKey(),
  });
  const [state, setState] = useState(read);
  useEffect(() => {
    const changed = () => setState(read());
    listeners.add(changed);
    return () => {
      listeners.delete(changed);
    };
  }, []);
  return state;
}

/** A token of the theme as it is now (tokens.css), for what is drawn in code: canvas, 3D. */
export function themeToken(name: string): string {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

// Tokens read for drawing, kept per theme: a canvas asks for them every frame.
let tokens: { key: string; values: Map<string, string> } = {
  key: '',
  values: new Map(),
};

/**
 * An RGB triplet of the theme ("2 132 199", tokens.css --NAME-rgb), for a canvas to draw
 * at an alpha of its own: `rgb(${rgbToken('glow')} / 0.4)`.
 */
export function rgbToken(name: string): string {
  const key = tokenKey();
  if (tokens.key !== key) tokens = { key, values: new Map() };
  let value = tokens.values.get(name);
  if (value === undefined) {
    value = (typeof document === 'undefined' ? '' : themeToken(`--${name}-rgb`)) || '128 128 128';
    tokens.values.set(name, value);
  }
  return value;
}

/** A number of the theme (tokens.css --NAME), for a canvas: how strongly it draws. */
export function numberToken(name: string, otherwise: number): number {
  const key = tokenKey();
  if (tokens.key !== key) tokens = { key, values: new Map() };
  let value = tokens.values.get(`#${name}`);
  if (value === undefined) {
    value = typeof document === 'undefined' ? '' : themeToken(`--${name}`);
    tokens.values.set(`#${name}`, value);
  }
  const n = Number.parseFloat(value);
  return Number.isFinite(n) ? n : otherwise;
}

/**
 * How light drawn on a canvas adds up: added together on the night ground, where it
 * shines; laid over on paper, where added light would vanish into white.
 */
export function glowComposite(): GlobalCompositeOperation {
  return typeof document !== 'undefined' && document.documentElement.dataset.theme === 'light'
    ? 'source-over'
    : 'lighter';
}

// In development a style sheet swapped in place changes tokens without a theme change.
if (import.meta.hot) {
  import.meta.hot.on('vite:afterUpdate', () => {
    epoch += 1;
    listeners.forEach((listener) => listener());
  });
}
