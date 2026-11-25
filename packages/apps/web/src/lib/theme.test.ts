import { afterEach, expect, test } from 'vitest';
import { setTheme, themeChoice, themeOf } from './theme';

afterEach(() => {
  localStorage.clear();
  delete document.documentElement.dataset.theme;
});

test('a theme chosen is kept and applied; the system one is no choice kept', () => {
  setTheme('light');
  expect(themeChoice()).toBe('light');
  expect(document.documentElement.dataset.theme).toBe('light');
  setTheme('system');
  expect(localStorage.getItem('knoria:theme')).toBeNull();
  expect(themeChoice()).toBe('system');
  expect(document.documentElement.dataset.theme).toBe(themeOf('system'));
});

test('anything else kept is read as no choice', () => {
  localStorage.setItem('knoria:theme', 'sepia');
  expect(themeChoice()).toBe('system');
});
