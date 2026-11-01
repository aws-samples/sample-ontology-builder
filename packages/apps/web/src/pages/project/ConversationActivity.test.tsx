import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { expect, test, vi } from 'vitest';
import { ConversationActivity, HistoryHost, HistoryRecord } from './ConversationActivity';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

test('standalone records keep their original inline rendering', () => {
  const { container } = render(
    <HistoryRecord kind="selection" id="choice">
      <p>Saved choice</p>
    </HistoryRecord>,
  );
  expect(screen.getByText('Saved choice')).toBeVisible();
  expect(container.querySelector('.conversation-activity-entry')).toBeNull();
});

test('records wait without an inline duplicate while the host mounts', () => {
  const { container } = render(
    <HistoryHost.Provider value={null}>
      <HistoryRecord kind="process" id="run">
        <p>Finished process</p>
      </HistoryRecord>
    </HistoryHost.Provider>,
  );
  expect(container).toBeEmptyDOMElement();
  expect(screen.queryByText('Finished process')).toBeNull();
});

test.each([null, undefined])('inactive records stay inline with host %s', (host) => {
  render(
    <HistoryHost.Provider value={host}>
      <HistoryRecord kind="process" id="running" active={false}>
        <p>Current progress</p>
      </HistoryRecord>
    </HistoryHost.Provider>,
  );
  expect(screen.getByText('Current progress')).toBeVisible();
});

function Conversation({
  onSubmit,
  includeSelection = true,
}: {
  onSubmit: () => void;
  includeSelection?: boolean;
}) {
  const [host, setHost] = useState<HTMLDivElement | null>(null);
  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        onSubmit();
      }}
    >
      <HistoryHost.Provider value={host}>
        <div data-testid="original-locations">
          <HistoryRecord kind="process" id="run-1" label="First process">
            <details>
              <summary>Process details</summary>
              <p>Checked the saved sources</p>
            </details>
          </HistoryRecord>
          {includeSelection && (
            <HistoryRecord kind="selection" id="choice-1" label="First choice">
              <p>Submitted purchase scope</p>
            </HistoryRecord>
          )}
          <HistoryRecord kind="selection" id="choice-2">
            <p>Submitted second scope</p>
          </HistoryRecord>
          <HistoryRecord kind="process" id="current" active={false}>
            <p>Current progress</p>
          </HistoryRecord>
        </div>
        <ConversationActivity onHost={setHost} />
      </HistoryHost.Provider>
    </form>
  );
}

test('different records share one initially closed history and toggle without submitting', async () => {
  const onSubmit = vi.fn();
  const user = userEvent.setup();
  const { container } = render(<Conversation onSubmit={onSubmit} />);
  const history = container.querySelector<HTMLDetailsElement>('.conversation-activity')!;
  const original = screen.getByTestId('original-locations');
  expect(history.open).toBe(false);
  expect(
    [...history.querySelectorAll('.conversation-activity-entry')].map((record) => [
      record.getAttribute('data-kind'),
      record.getAttribute('data-record-id'),
    ]),
  ).toEqual([
    ['process', 'run-1'],
    ['selection', 'choice-1'],
    ['selection', 'choice-2'],
  ]);
  const process = history.querySelector('[data-record-id="run-1"]')!;
  expect(process).toHaveAttribute('aria-label', 'First process');
  expect(process).toHaveAttribute('title', 'First process');
  expect(within(original).queryByText('Submitted purchase scope')).toBeNull();
  expect(within(original).getByText('Current progress')).toBeVisible();
  expect(screen.getByText('Submitted purchase scope')).not.toBeVisible();

  await user.click(screen.getByText('activity.title'));
  expect(history.open).toBe(true);
  expect(screen.getByText('Submitted purchase scope')).toBeVisible();
  expect(screen.getByText('Submitted second scope')).toBeVisible();
  await user.click(screen.getByText('Process details'));
  expect(screen.getByText('Checked the saved sources')).toBeVisible();
  await user.click(screen.getByText('activity.title'));
  expect(history.open).toBe(false);
  expect(screen.getByText('Submitted purchase scope')).not.toBeVisible();
  expect(onSubmit).not.toHaveBeenCalled();
});

test('removing a record removes its portal without disturbing another record', () => {
  const { container, rerender, unmount } = render(<Conversation onSubmit={vi.fn()} />);
  const retained = container.querySelector('[data-record-id="choice-2"]');
  rerender(<Conversation onSubmit={vi.fn()} includeSelection={false} />);
  expect(screen.queryByText('Submitted purchase scope')).toBeNull();
  expect(container.querySelector('[data-record-id="choice-2"]')).toBe(retained);
  expect(container.querySelectorAll('.conversation-activity-entry')).toHaveLength(2);
  unmount();
  expect(screen.queryByText('Submitted second scope')).toBeNull();
});

test('an empty history still supplies its host for later records', () => {
  const onHost = vi.fn();
  const { container, unmount } = render(<ConversationActivity onHost={onHost} />);
  const host = container.querySelector('.conversation-activity-body');
  expect(onHost.mock.calls.at(-1)?.[0]).toBe(host);
  expect(host).toBeEmptyDOMElement();
  expect(container.querySelector('details')).not.toHaveAttribute('open');
  unmount();
  expect(onHost.mock.calls.at(-1)?.[0]).toBeNull();
});
