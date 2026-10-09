import { act, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { vi } from 'vitest';
import { Dialog } from './Dialog';

test('closing a dialog opened inside another leaves the outer one open', async () => {
  const outerClosed = vi.fn();
  function Nested() {
    const [inner, setInner] = useState(true);
    return (
      <Dialog open title="바깥" onClose={outerClosed}>
        <Dialog open={inner} title="안쪽" onClose={() => setInner(false)}>
          <p>안</p>
        </Dialog>
      </Dialog>
    );
  }
  render(<Nested />);
  const inner = screen.getByRole('dialog', { name: '안쪽' });
  await userEvent.click(within(inner).getAllByRole('button', { name: '닫기' }).at(-1)!);
  expect(outerClosed).not.toHaveBeenCalled();
});

test('opening gives the focus to the first thing in the dialog, not to its close button', () => {
  const showModal = HTMLDialogElement.prototype.showModal;
  // As the browser does: the dialog's first focusable descendant gets the focus.
  HTMLDialogElement.prototype.showModal = function (this: HTMLDialogElement) {
    this.open = true;
    this.querySelector<HTMLElement>('input, button, textarea, select')?.focus();
  };
  render(
    <Dialog open title="새 프로젝트" onClose={() => {}}>
      <label>
        이름 <input />
      </label>
    </Dialog>,
  );
  expect(screen.getByRole('textbox', { name: '이름' })).toHaveFocus();
  HTMLDialogElement.prototype.showModal = showModal;
});

test('a close event that arrives after the dialog was opened again leaves it open', async () => {
  // The platform fires `close` a task after the closing, in Chromium at times a frame
  // later: a dialog closed and opened again at once (the gear, then Enter) meets the old
  // closing's event open.
  const close = HTMLDialogElement.prototype.close;
  HTMLDialogElement.prototype.close = function (this: HTMLDialogElement) {
    this.open = false;
  };
  function Reopened() {
    const [open, setOpen] = useState(true);
    return (
      <>
        <button type="button" onClick={() => setOpen(true)}>
          열기
        </button>
        <Dialog open={open} title="설정" onClose={() => setOpen(false)}>
          <p>안</p>
        </Dialog>
      </>
    );
  }
  try {
    const { container } = render(<Reopened />);
    const dialog = container.querySelector('dialog')!;
    await userEvent.click(within(dialog).getByRole('button', { name: '닫기' }));
    expect(dialog.open).toBe(false);
    await userEvent.click(screen.getByRole('button', { name: '열기' }));
    expect(dialog.open).toBe(true);
    act(() => {
      dialog.dispatchEvent(new Event('close'));
    });
    expect(dialog.open).toBe(true);
  } finally {
    HTMLDialogElement.prototype.close = close;
  }
});
