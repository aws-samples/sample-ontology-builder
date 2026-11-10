import { act, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import { HistoryRecord } from './ConversationActivity';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

test('current work remains inline and has no history button', () => {
  render(
    <HistoryRecord kind="process" id="running" active={false}>
      <p>Current progress</p>
    </HistoryRecord>,
  );
  expect(screen.getByText('Current progress')).toBeVisible();
  expect(screen.queryByRole('button')).toBeNull();
});

test('each reply opens only its own record without expanding or submitting the conversation', async () => {
  const onSubmit = vi.fn();
  const user = userEvent.setup();
  const { container } = render(
    <form onSubmit={onSubmit}>
      <section aria-label="First reply">
        <p>First answer</p>
        <HistoryRecord kind="process" id="first" label="First question" detail="44s">
          <p>Checked the first sources</p>
        </HistoryRecord>
      </section>
      <section aria-label="Second reply">
        <p>Second answer</p>
        <HistoryRecord kind="process" id="second" label="Second question" detail="17s">
          <p>Checked the second sources</p>
        </HistoryRecord>
      </section>
    </form>,
  );
  const first = within(screen.getByRole('region', { name: 'First reply' })).getByRole('button');
  const second = within(screen.getByRole('region', { name: 'Second reply' })).getByRole('button');
  expect(first).toHaveAttribute('aria-haspopup', 'dialog');
  expect(first).toHaveAttribute('aria-expanded', 'false');
  expect(screen.queryByText('Checked the first sources')).toBeNull();
  expect(container.querySelector('details')).toBeNull();

  await user.click(first);
  const dialog = screen.getByRole('dialog', { name: 'progress.history' });
  expect(dialog.id).toBe(first.getAttribute('aria-controls'));
  expect(within(dialog).getByText('First question')).toBeVisible();
  expect(within(dialog).getByText('Checked the first sources')).toBeVisible();
  expect(within(dialog).queryByText('Checked the second sources')).toBeNull();
  await user.click(within(dialog).getByRole('button', { name: 'close' }));
  expect(screen.queryByRole('dialog')).toBeNull();

  await user.click(second);
  const next = screen.getByRole('dialog');
  expect(within(next).getByText('Second question')).toBeVisible();
  expect(within(next).queryByText('Checked the first sources')).toBeNull();
  act(() => next.dispatchEvent(new Event('cancel', { cancelable: true })));
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(second).toHaveAttribute('aria-expanded', 'false');
  expect(onSubmit).not.toHaveBeenCalled();
});

test('an accepted choice opens separately and closes when intake must resume', async () => {
  const user = userEvent.setup();
  const view = (active: boolean) => (
    <HistoryRecord kind="selection" id="choice" active={active} label="Purchase choices">
      <p>Choice details</p>
    </HistoryRecord>
  );
  const { rerender } = render(view(true));
  await user.click(screen.getByRole('button', { name: 'activity.selection' }));
  expect(within(screen.getByRole('dialog')).getByText('Choice details')).toBeVisible();
  rerender(view(false));
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(screen.getByText('Choice details')).toBeVisible();
  rerender(view(true));
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(screen.getByRole('button', { name: 'activity.selection' })).toHaveAttribute(
    'aria-expanded',
    'false',
  );
});

test('replacing or removing a record cannot leave another question in its open popup', async () => {
  const user = userEvent.setup();
  const view = (id: string) => (
    <HistoryRecord kind="process" id={id}>
      <p>{id} details</p>
    </HistoryRecord>
  );
  const { rerender, unmount } = render(view('first'));
  await user.click(screen.getByRole('button'));
  rerender(view('second'));
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(screen.queryByText('first details')).toBeNull();
  await user.click(screen.getByRole('button'));
  expect(screen.getByText('second details')).toBeVisible();
  unmount();
  expect(screen.queryByRole('dialog')).toBeNull();
});
