import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import { RegistrationFilesDialog } from './RegistrationFilesDialog';

test('files are prepared only after review, and unsupported selections can be removed', async () => {
  const prepare = vi.fn();
  const file = new File(['question,expected\nOrders?,12'], 'questions.csv', { type: 'text/csv' });
  render(
    <RegistrationFilesDialog
      initialFiles={[file, new File(['legacy'], 'old.xls')]}
      existing={[]}
      busy={false}
      onClose={() => {}}
      onPrepare={prepare}
    />,
  );
  expect(prepare).not.toHaveBeenCalled();
  expect(screen.getByRole('alert')).toHaveTextContent('old.xls');
  expect(screen.getByRole('button', { name: '초안 만들기' })).toBeDisabled();
  await userEvent.click(screen.getByRole('button', { name: 'old.xls 선택 해제' }));
  await userEvent.click(screen.getByRole('button', { name: '초안 만들기' }));
  expect(prepare).toHaveBeenCalledExactlyOnceWith([file]);
});

test('existing files count toward the session limits and cancellation uploads nothing', async () => {
  const prepare = vi.fn();
  const close = vi.fn();
  render(
    <RegistrationFilesDialog
      initialFiles={[new File(['next'], 'next.csv')]}
      existing={Array.from({ length: 5 }, (_, index) => ({
        id: String(index),
        name: `existing-${index}.csv`,
        format: 'csv',
        size: 2 * 1024 ** 2,
        ready: true,
      }))}
      busy={false}
      onClose={close}
      onPrepare={prepare}
    />,
  );
  expect(screen.getByRole('alert')).toHaveTextContent('5개');
  expect(screen.getByRole('alert')).toHaveTextContent('8 MiB');
  expect(screen.getByRole('button', { name: '초안 만들기' })).toBeDisabled();
  await userEvent.click(screen.getByRole('button', { name: '취소' }));
  expect(close).toHaveBeenCalledOnce();
  expect(prepare).not.toHaveBeenCalled();
});
