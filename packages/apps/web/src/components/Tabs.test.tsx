import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { expect, test } from 'vitest';
import { panelId, TabList, tabId } from './Tabs';

function Three() {
  const [tab, setTab] = useState<'a' | 'b' | 'c'>('a');
  return (
    <>
      <TabList
        label="views"
        idBase="v"
        tabs={['a', 'b', 'c'] as const}
        value={tab}
        onChange={setTab}
        render={(key) => key.toUpperCase()}
      />
      <div role="tabpanel" id={panelId('v', tab)} aria-labelledby={tabId('v', tab)}>
        {tab}
      </div>
    </>
  );
}

test('tabs are one Tab stop; the arrows, Home and End move and select; each names its panel', async () => {
  render(<Three />);
  const tabs = screen.getAllByRole('tab');
  expect(tabs.map((t) => t.tabIndex)).toEqual([0, -1, -1]);
  expect(tabs[0]).toHaveAttribute('aria-controls', 'v-panel-a');
  tabs[0].focus();
  await userEvent.keyboard('{ArrowRight}');
  expect(tabs[1]).toHaveFocus();
  expect(tabs[1]).toHaveAttribute('aria-selected', 'true');
  expect(screen.getByRole('tabpanel', { name: 'B' })).toHaveTextContent('b');
  await userEvent.keyboard('{End}');
  expect(tabs[2]).toHaveAttribute('aria-selected', 'true');
  await userEvent.keyboard('{ArrowRight}');
  expect(tabs[0]).toHaveFocus();
  await userEvent.keyboard('{ArrowLeft}');
  expect(tabs[2]).toHaveFocus();
  await userEvent.keyboard('{Home}');
  expect(tabs[0]).toHaveAttribute('aria-selected', 'true');
});
