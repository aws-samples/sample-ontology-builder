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

test('Escape clears the selected item before another Enter, and a late close cannot clear the new one', async () => {
  const close = HTMLDialogElement.prototype.close;
  // Chromium queues the close event; keep it until after the next item is opened.
  HTMLDialogElement.prototype.close = function (this: HTMLDialogElement) {
    this.open = false;
  };
  function Citations() {
    const [selected, setSelected] = useState<number | null>(1);
    return (
      <>
        {[1, 2].map((id) => (
          <button
            key={id}
            type="button"
            aria-expanded={selected === id}
            onClick={() => setSelected(id)}
          >
            인용 {id}
          </button>
        ))}
        <Dialog open={selected !== null} title="인용" onClose={() => setSelected(null)}>
          <p>{selected}</p>
        </Dialog>
      </>
    );
  }
  try {
    render(<Citations />);
    const dialog = screen.getByRole<HTMLDialogElement>('dialog', { name: '인용' });
    const cancel = new Event('cancel', { cancelable: true });
    act(() => {
      if (dialog.dispatchEvent(cancel)) dialog.close();
    });
    expect(cancel.defaultPrevented).toBe(true);
    expect(dialog.open).toBe(false);
    expect(screen.getByRole('button', { name: '인용 1' })).toHaveAttribute(
      'aria-expanded',
      'false',
    );
    const next = screen.getByRole('button', { name: '인용 2' });
    next.focus();
    await userEvent.keyboard('{Enter}');
    expect(dialog.open).toBe(true);
    expect(next).toHaveAttribute('aria-expanded', 'true');
    act(() => dialog.dispatchEvent(new Event('close')));
    expect(dialog.open).toBe(true);
    expect(next).toHaveAttribute('aria-expanded', 'true');
  } finally {
    HTMLDialogElement.prototype.close = close;
  }
});

test('an inner dialog cancel leaves its outer dialog open', () => {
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
  const outer = screen.getByRole<HTMLDialogElement>('dialog', { name: '바깥' });
  const inner = screen.getByRole<HTMLDialogElement>('dialog', { name: '안쪽' });
  const cancel = new Event('cancel', { cancelable: true, bubbles: true });
  act(() => inner.dispatchEvent(cancel));
  expect(cancel.defaultPrevented).toBe(true);
  expect(inner.open).toBe(false);
  expect(outer.open).toBe(true);
  expect(outerClosed).not.toHaveBeenCalled();
});

test('a native view can consume Escape before the dialog, then release the next Escape', () => {
  const closed = vi.fn();
  function Window() {
    const [open, setOpen] = useState(true);
    return (
      <Dialog
        open={open}
        title="탐색"
        onClose={() => {
          closed();
          setOpen(false);
        }}
      >
        <p>선택한 층</p>
      </Dialog>
    );
  }
  render(<Window />);
  const dialog = screen.getByRole<HTMLDialogElement>('dialog', { name: '탐색' });
  const consume = vi.fn((event: Event) => event.preventDefault());
  const close = HTMLDialogElement.prototype.close;
  // The browser queues its close notification; this check observes the cancel
  // dispatch itself. The delayed notification is covered by the reopening test.
  HTMLDialogElement.prototype.close = function (this: HTMLDialogElement) {
    this.open = false;
  };
  // A nested view mounts after the dialog. Capture gives its cancellation priority;
  // not stopping propagation also verifies the dialog respects defaultPrevented.
  dialog.addEventListener('cancel', consume, true);
  try {
    act(() => dialog.dispatchEvent(new Event('cancel', { cancelable: true })));
    expect(consume).toHaveBeenCalledOnce();
    expect(closed).not.toHaveBeenCalled();
    expect(dialog.open).toBe(true);
    dialog.removeEventListener('cancel', consume, true);
    act(() => dialog.dispatchEvent(new Event('cancel', { cancelable: true })));
    expect(closed).toHaveBeenCalledOnce();
    expect(dialog.open).toBe(false);
  } finally {
    dialog.removeEventListener('cancel', consume, true);
    HTMLDialogElement.prototype.close = close;
  }
});

test('a window drawn only while open, opening the next and closing itself, leaves that one the way back', async () => {
  // As the browser does: showModal keeps what had the focus, close gives it back. A modal
  // taken out of the page while open gives back nothing (the focus falls to <body>).
  const showModal = HTMLDialogElement.prototype.showModal;
  const close = HTMLDialogElement.prototype.close;
  const before = new WeakMap<HTMLDialogElement, Element | null>();
  HTMLDialogElement.prototype.showModal = function (this: HTMLDialogElement) {
    before.set(this, document.activeElement);
    this.open = true;
  };
  HTMLDialogElement.prototype.close = function (this: HTMLDialogElement) {
    this.open = false;
    (before.get(this) as HTMLElement | null)?.focus();
    this.dispatchEvent(new Event('close'));
  };
  const closed = vi.fn();
  function Chain() {
    const [first, setFirst] = useState(false);
    const [next, setNext] = useState(false);
    return (
      <>
        <button type="button" onClick={() => setFirst(true)}>
          결정 보기
        </button>
        {first && (
          <Dialog
            open
            title="전체 결정"
            onClose={() => {
              closed();
              setFirst(false);
            }}
          >
            <button
              type="button"
              onClick={() => {
                setFirst(false);
                setNext(true);
              }}
            >
              검토
            </button>
          </Dialog>
        )}
        <Dialog open={next} title="검토 대기 제안" onClose={() => setNext(false)}>
          <p>안</p>
        </Dialog>
      </>
    );
  }
  try {
    render(<Chain />);
    const opener = screen.getByRole('button', { name: '결정 보기' });
    opener.focus();
    await userEvent.click(opener);
    await userEvent.click(screen.getByRole('button', { name: '검토' }));
    // Its own closing, as it left the page, is not answered as a person's closing.
    expect(closed).not.toHaveBeenCalled();
    const next = screen.getByRole<HTMLDialogElement>('dialog', { name: '검토 대기 제안' });
    expect(next.open).toBe(true);
    act(() => next.close());
    expect(opener).toHaveFocus();
  } finally {
    HTMLDialogElement.prototype.showModal = showModal;
    HTMLDialogElement.prototype.close = close;
  }
});
