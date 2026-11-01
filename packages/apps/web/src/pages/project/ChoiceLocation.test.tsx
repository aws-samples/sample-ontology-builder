import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { expect, test, vi } from 'vitest';
import { ChoiceLocation } from './ChoiceLocation';

function Selection({ submit }: { submit: (value: string) => void }) {
  const [value, setValue] = useState('');
  return (
    <>
      <label>
        Current choice
        <input value={value} onChange={(event) => setValue(event.target.value)} />
      </label>
      <button onClick={() => submit(value)}>Submit choice</button>
    </>
  );
}

test('pending input exists once at the current surface while its historical position is read-only', async () => {
  const host = document.createElement('div');
  document.body.append(host);
  const submit = vi.fn();
  const view = render(
    <section aria-label="History">
      <p>No other result yet</p>
      <ChoiceLocation active host={host}>
        <Selection submit={submit} />
      </ChoiceLocation>
    </section>,
  );
  expect(within(screen.getByRole('region', { name: 'History' })).queryByRole('textbox')).toBeNull();
  expect(within(host).getByRole('textbox')).toBeInTheDocument();
  const user = userEvent.setup();
  await user.type(within(host).getByRole('textbox'), 'Reviewed choice');
  view.rerender(
    <section aria-label="History">
      <p>Another completed result arrived</p>
      <ChoiceLocation active host={host}>
        <Selection submit={submit} />
      </ChoiceLocation>
    </section>,
  );
  expect(within(host).getByRole('textbox')).toHaveValue('Reviewed choice');
  expect(screen.getAllByRole('textbox')).toHaveLength(1);
  await user.click(within(host).getByRole('button', { name: 'Submit choice' }));
  expect(submit).toHaveBeenCalledExactlyOnceWith('Reviewed choice');
  view.rerender(
    <section aria-label="History">
      <ChoiceLocation active={false} host={host}>
        <p>Submitted</p>
      </ChoiceLocation>
    </section>,
  );
  expect(host).toBeEmptyDOMElement();
  expect(
    within(screen.getByRole('region', { name: 'History' })).getByText('Submitted'),
  ).toBeInTheDocument();
  view.unmount();
  host.remove();
});

test('before the current surface is mounted no historical interactive duplicate appears', () => {
  render(
    <ChoiceLocation active host={null}>
      <button>Submit choice</button>
    </ChoiceLocation>,
  );
  expect(screen.queryByRole('button')).toBeNull();
  expect(screen.queryByText(/미해결 항목/)).toBeNull();
});
