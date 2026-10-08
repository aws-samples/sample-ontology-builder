import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MotionConfig } from 'motion/react';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, expect, test } from 'vitest';
import { Drill, DrillProvider } from './Drill';

let root: HTMLDivElement;
beforeEach(() => {
  root = document.createElement('div');
  root.id = 'root';
  document.body.append(root);
});
afterEach(() => root.remove());

// As the app runs for a reader who asks for less motion: every step is instant, which is
// also what lets jsdom, which cannot lay out, see a step end. e2e runs the motion itself.
const still = (ui: ReactNode) => <MotionConfig reducedMotion="always">{ui}</MotionConfig>;

const frames = () => act(() => new Promise((done) => requestAnimationFrame(() => done(null))));

function page(motion = false) {
  const wrap = motion ? (ui: ReactNode) => ui : still;
  render(
    wrap(
      <DrillProvider>
        <button type="button">before</button>
        <Drill
          id="k"
          title="Knowledge"
          card={<span>3 concepts</span>}
          popover={({ drill }) => (
            <div>
              <button type="button" onClick={() => drill('customer')}>
                Customer
              </button>
              <button type="button" onClick={() => drill('order')}>
                Order
              </button>
            </div>
          )}
          panelTitle={(detail) => `About ${detail}`}
          panel={({ detail }) => (
            <div>
              <p>{detail} lives in 3 tables</p>
              <button type="button">See in graph</button>
            </div>
          )}
        />
      </DrillProvider>,
    ),
    { container: root },
  );
  return screen.getByRole('button', { name: 'Knowledge' });
}

test('a card opens into a popover that takes the focus, with the page behind it inert', async () => {
  const card = page();
  expect(card).toHaveAttribute('aria-haspopup', 'dialog');
  // Named by its title, the gist it shows is its description.
  expect(card).toHaveAccessibleDescription('3 concepts');
  await userEvent.click(card);
  await frames();
  const popover = screen.getByRole('dialog', { name: 'Knowledge' });
  expect(popover).toHaveAttribute('aria-modal', 'true');
  expect(popover).toHaveFocus();
  expect(root.inert).toBe(true);
  expect(popover.closest('#root')).toBeNull();
});

test('Tab stays inside the popover, round and round', async () => {
  const card = page();
  await userEvent.click(card);
  await frames();
  const popover = screen.getByRole('dialog', { name: 'Knowledge' });
  const [close, customer, order] = within(popover).getAllByRole('button');
  order.focus();
  await userEvent.tab();
  expect(close).toHaveFocus();
  await userEvent.tab({ shift: true });
  expect(order).toHaveFocus();
  customer.focus();
  await userEvent.tab();
  expect(order).toHaveFocus();
});

test('Escape closes one step at a time, and the focus goes back to what opened each', async () => {
  const card = page();
  await userEvent.click(card);
  await frames();
  const popover = screen.getByRole('dialog', { name: 'Knowledge' });
  const customer = within(popover).getByRole('button', { name: 'Customer' });
  await userEvent.click(customer);
  await frames();
  const panel = screen.getByRole('dialog', { name: 'About customer' });
  expect(panel).toHaveFocus();
  expect(within(panel).getByText('customer lives in 3 tables')).toBeInTheDocument();
  // The popover waits behind the panel, out of reach.
  expect(popover).toHaveAttribute('inert');

  await userEvent.keyboard('{Escape}');
  await waitFor(() => expect(screen.queryByRole('dialog', { name: 'About customer' })).toBeNull());
  expect(popover).not.toHaveAttribute('inert');
  expect(within(popover).getByRole('button', { name: 'Customer' })).toHaveFocus();

  await userEvent.keyboard('{Escape}');
  await screen.findByRole('button', { name: 'Knowledge' });
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull(), { timeout: 4000 });
  expect(root.inert).toBe(false);
  expect(screen.getByRole('button', { name: 'Knowledge' })).toHaveFocus();
});

test('the scrim and the close buttons step back the same way', async () => {
  const card = page();
  await userEvent.click(card);
  await frames();
  await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Order' }));
  await frames();
  const panel = screen.getByRole('dialog', { name: 'About order' });
  await userEvent.click(within(panel).getByRole('button', { name: '닫기' }));
  await waitFor(() => expect(screen.getAllByRole('dialog')).toHaveLength(1));
  await userEvent.click(document.querySelector('.drill-scrim')!);
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull(), { timeout: 4000 });
});

test('one drill is open at a time', async () => {
  render(
    still(
      <DrillProvider>
        <Drill id="a" title="A" card={<span>card a</span>} popover={() => <p>inside a</p>} />
        <Drill id="b" title="B" card={<span>card b</span>} popover={() => <p>inside b</p>} />
      </DrillProvider>,
    ),
    { container: root },
  );
  await userEvent.click(screen.getByRole('button', { name: 'A' }));
  await frames();
  expect(screen.getAllByRole('dialog')).toHaveLength(1);
  expect(screen.getByRole('dialog', { name: 'A' })).toBeInTheDocument();
});

test('with motion on, the steps and the focus are the same', async () => {
  const card = page(true);
  await userEvent.click(card);
  await frames();
  const popover = screen.getByRole('dialog', { name: 'Knowledge' });
  expect(popover).toHaveFocus();
  await userEvent.click(within(popover).getByRole('button', { name: 'Customer' }));
  await frames();
  expect(screen.getByRole('dialog', { name: 'About customer' })).toHaveFocus();
  await userEvent.keyboard('{Escape}');
  await waitFor(() =>
    expect(within(popover).getByRole('button', { name: 'Customer' })).toHaveFocus(),
  );
  await userEvent.keyboard('{Escape}');
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  await waitFor(() => expect(screen.getByRole('button', { name: 'Knowledge' })).toHaveFocus());
  expect(root.inert).toBe(false);
});
