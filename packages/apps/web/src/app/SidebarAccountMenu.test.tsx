import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import i18n from '../i18n';
import { pressInSafari } from '../test-safari';
import { SessionContext } from './auth';
import { SidebarAccountMenu } from './SidebarAccountMenu';

const nativeShowPopover = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'showPopover');
beforeEach(() => {
  // jsdom has no top layer; browser checks cover positioning and clipping.
  Object.defineProperty(HTMLElement.prototype, 'showPopover', {
    configurable: true,
    value(this: HTMLElement) {
      this.style.display = 'block';
    },
  });
});
afterEach(async () => {
  if (nativeShowPopover)
    Object.defineProperty(HTMLElement.prototype, 'showPopover', nativeShowPopover);
  else Reflect.deleteProperty(HTMLElement.prototype, 'showPopover');
  await act(() => i18n.changeLanguage('ko'));
});

test('account row opens supported actions above it and Escape returns focus', async () => {
  const signOut = vi.fn();
  render(
    <SessionContext.Provider value={{ name: 'yunwoong', signOut }}>
      <SidebarAccountMenu>
        <button>프로젝트 설정</button>
      </SidebarAccountMenu>
    </SessionContext.Provider>,
  );
  const trigger = screen.getByRole('button', { name: '계정: yunwoong' });
  expect(trigger).toHaveTextContent('yunwoong');
  expect(screen.queryByRole('button', { name: '로그아웃' })).toBeNull();
  await userEvent.click(trigger);
  expect(screen.getByRole('button', { name: '프로젝트 설정' })).toHaveFocus();
  expect(screen.queryByText('라이트 모드')).toBeNull();
  expect(screen.queryByText('문서')).toBeNull();
  expect(screen.queryByText(/v0\./)).toBeNull();
  await userEvent.keyboard('{Escape}');
  expect(trigger).toHaveFocus();
  expect(trigger).toHaveAttribute('aria-expanded', 'false');
  await userEvent.click(trigger);
  await userEvent.click(screen.getByRole('button', { name: '로그아웃' }));
  expect(signOut).toHaveBeenCalledOnce();
});

test('language can be changed from the account menu; unavailable logout is omitted', async () => {
  render(
    <SessionContext.Provider value={{ name: 'Developer' }}>
      <SidebarAccountMenu />
    </SessionContext.Provider>,
  );
  await userEvent.click(screen.getByRole('button', { name: '계정: Developer' }));
  expect(screen.queryByRole('button', { name: '로그아웃' })).toBeNull();
  await userEvent.click(screen.getByRole('button', { name: '언어' }));
  await userEvent.keyboard('{ArrowRight}');
  expect(screen.getByRole('button', { name: '한국어' })).toHaveFocus();
  await userEvent.keyboard('{ArrowDown}');
  expect(screen.getByRole('button', { name: '日本語' })).toHaveFocus();
  await userEvent.keyboard('{Escape}');
  expect(screen.getByRole('button', { name: '언어' })).toHaveFocus();
  expect(screen.getByRole('button', { name: '계정: Developer' })).toHaveAttribute(
    'aria-expanded',
    'true',
  );
  await userEvent.keyboard('{ArrowRight}');
  await userEvent.click(screen.getByRole('button', { name: 'English' }));
  expect(i18n.resolvedLanguage).toBe('en');
  expect(screen.getByRole('button', { name: 'Account: Developer' })).toHaveAttribute(
    'aria-expanded',
    'false',
  );
});

test('its choices answer a press in Safari, which gives a button no focus', async () => {
  render(
    <SessionContext.Provider value={{ name: 'Developer' }}>
      {/* On a phone the sidebar is a drawer, and the drawer takes a focus. */}
      <div tabIndex={-1}>
        <SidebarAccountMenu />
      </div>
    </SessionContext.Provider>,
  );
  pressInSafari(screen.getByRole('button', { name: '계정: Developer' }));
  pressInSafari(screen.getByRole('button', { name: '언어' }));
  pressInSafari(screen.getByRole('button', { name: 'English' }));
  expect(await screen.findByRole('button', { name: 'Account: Developer' })).toHaveAttribute(
    'aria-expanded',
    'false',
  );
  expect(i18n.resolvedLanguage).toBe('en');
});
