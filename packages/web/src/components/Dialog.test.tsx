import { render, screen, within } from '@testing-library/react';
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
