import { useEffect } from 'react';
import { act, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import { ReviewConnections } from './ReviewConnections';

const built = vi.hoisted(() => vi.fn());
vi.mock('../project/GraphGlance', () => ({ GraphGlance: () => null }));
vi.mock('./KnowledgeDiorama', () => ({
  default: function Model({ onReady }: { onReady: () => void }) {
    useEffect(() => {
      built(onReady);
    }, [onReady]);
    return <div>Model scene</div>;
  },
}));

test('the modal stays loading until the model reports ready, including on reopen', async () => {
  const user = userEvent.setup();
  render(
    <ReviewConnections
      snapshot={
        { tables: [], joins: [], metrics: [], concepts: [] } as unknown as KnowledgeSnapshot
      }
      tables={[]}
    />,
  );
  await user.click(screen.getByRole('button', { name: '모형으로 연결 살펴보기' }));
  const dialog = screen.getByRole('dialog', { name: '현재 지식과의 연결' });
  expect(within(dialog).getByRole('status')).toHaveTextContent('연결을 그리는 중');
  await screen.findByText('Model scene');
  expect(dialog.querySelector('.review-model-content')).toHaveAttribute('inert');
  await act(async () => built.mock.calls[0][0]());
  expect(within(dialog).queryByRole('status')).not.toBeInTheDocument();
  expect(dialog.querySelector('.review-model-content')).not.toHaveAttribute('inert');
  expect(built).toHaveBeenCalledTimes(1);
  await user.click(within(dialog).getByRole('button', { name: '닫기' }));
  await user.click(screen.getByRole('button', { name: '모형으로 연결 살펴보기' }));
  expect(within(screen.getByRole('dialog')).getByRole('status')).toBeInTheDocument();
  expect(built).toHaveBeenCalledTimes(2);
  await act(async () => built.mock.calls[1][0]());
  expect(within(screen.getByRole('dialog')).queryByRole('status')).not.toBeInTheDocument();
});
