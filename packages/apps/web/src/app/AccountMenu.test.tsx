import { render, screen } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import { setTheme } from '../lib/theme';
import { pressInSafari } from '../test-safari';
import { AccountMenu } from './AccountMenu';
import { SessionContext } from './auth';

afterEach(() => setTheme('system'));

test('every row of the menu has a mark before its words', () => {
  render(
    <SessionContext.Provider value={{ name: 'Developer', signOut: vi.fn() }}>
      <AccountMenu />
    </SessionContext.Provider>,
  );
  pressInSafari(screen.getByRole('button', { name: '계정: Developer' }));
  for (const row of [
    screen.getByRole('group', { name: '화면 테마' }),
    screen.getByRole('button', { name: '로그아웃' }),
    screen.getByRole('link', { name: '내 앱 연결 관리' }),
  ])
    expect(row.firstElementChild?.tagName).toBe('svg');
});

test('its choices answer a press in Safari, which gives a button no focus', () => {
  const signOut = vi.fn();
  render(
    <SessionContext.Provider value={{ name: 'Developer', signOut }}>
      <AccountMenu />
    </SessionContext.Provider>,
  );
  const avatar = screen.getByRole('button', { name: '계정: Developer' });

  pressInSafari(avatar);
  pressInSafari(screen.getByRole('button', { name: '라이트' }));
  expect(screen.getByRole('button', { name: '라이트' })).toHaveAttribute('aria-pressed', 'true');
  pressInSafari(screen.getByRole('button', { name: '로그아웃' }));
  expect(signOut).toHaveBeenCalledOnce();

  // The avatar's second press closes what the first opened, and so does one elsewhere.
  pressInSafari(avatar);
  expect(avatar).toHaveAttribute('aria-expanded', 'false');
  pressInSafari(avatar);
  expect(avatar).toHaveAttribute('aria-expanded', 'true');
  pressInSafari(document.body);
  expect(avatar).toHaveAttribute('aria-expanded', 'false');
});
