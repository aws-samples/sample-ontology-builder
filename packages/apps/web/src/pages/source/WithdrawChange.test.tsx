import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import { WithdrawChange } from './WithdrawChange';

test('ordinary withdrawal does not remember a rejection; memory needs an explicit reason', async () => {
  const confirm = vi.fn();
  render(
    <WithdrawChange
      title="Profile"
      busy={false}
      onConfirm={confirm}
      canRemember
      changes={['Profile 정의']}
    />,
  );
  await userEvent.click(screen.getByRole('button', { name: '제안 철회' }));
  const buttons = screen.getAllByRole('button', { name: '제안 철회' });
  await userEvent.click(buttons.at(-1)!);
  expect(confirm).toHaveBeenLastCalledWith(undefined);
  await userEvent.click(screen.getByRole('button', { name: '제안 철회' }));
  await userEvent.click(screen.getByLabelText('같은 전제의 제안을 다시 표시하지 않기'));
  const submit = screen.getAllByRole('button', { name: '제안 철회' }).at(-1)!;
  expect(submit).toBeDisabled();
  await userEvent.type(screen.getByLabelText('제외 이유'), '잘못된 정의입니다.');
  await userEvent.click(submit);
  expect(confirm).toHaveBeenLastCalledWith({ remember: true, reason: '잘못된 정의입니다.' });
});
