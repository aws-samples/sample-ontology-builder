import { useState } from 'react';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { vi } from 'vitest';
import { DatabasePicker } from './DatabasePicker';

function show(databases: string[], initial: string[] = []) {
  const changed = vi.fn();
  const submitted = vi.fn();
  function Form() {
    const [selected, setSelected] = useState(initial);
    return (
      <form
        onSubmit={(event) => {
          event.preventDefault();
          submitted(selected);
        }}
      >
        <DatabasePicker
          databases={databases}
          selected={selected}
          unit="데이터베이스"
          onChange={(next) => {
            setSelected(next);
            changed(next);
          }}
        />
        <button type="submit">저장</button>
      </form>
    );
  }
  render(<Form />);
  return { changed, submitted };
}

test('large lists keep selections across pages and case-insensitive searches', async () => {
  const { submitted } = show(
    Array.from({ length: 1000 }, (_, i) => `db_${String(i).padStart(3, '0')}`),
  );
  const list = () => screen.getByRole('group', { name: '데이터베이스' });
  expect(within(list()).getAllByRole('checkbox')).toHaveLength(50);
  await userEvent.click(screen.getByLabelText('db_000'));
  await userEvent.click(screen.getByRole('button', { name: '다음 페이지' }));
  await userEvent.click(screen.getByLabelText('db_050'));
  await userEvent.type(screen.getByRole('searchbox'), 'DB_999');
  expect(screen.getByLabelText('db_999')).not.toBeChecked();
  await userEvent.click(screen.getByLabelText('db_999'));
  await userEvent.clear(screen.getByRole('searchbox'));
  await userEvent.click(screen.getByLabelText('선택한 항목만'));
  expect(within(list()).getAllByRole('checkbox')).toHaveLength(3);
  expect(screen.getByLabelText('db_000')).toBeChecked();
  expect(screen.getByLabelText('db_050')).toBeChecked();
  expect(screen.getByLabelText('db_999')).toBeChecked();
  await userEvent.click(screen.getByRole('button', { name: '저장' }));
  expect(submitted).toHaveBeenCalledWith(['db_000', 'db_050', 'db_999']);
});

test('bulk selection applies to every search match and leaves hidden selections intact', async () => {
  const sales = Array.from({ length: 120 }, (_, i) => `sales_${i}`);
  const { changed, submitted } = show(['other', ...sales], ['other']);
  await userEvent.type(screen.getByRole('searchbox'), 'sales_');
  await userEvent.click(screen.getByRole('button', { name: '검색 결과 120개 선택' }));
  expect(changed).toHaveBeenLastCalledWith(['other', ...sales]);
  await userEvent.click(screen.getByRole('button', { name: '검색 결과 선택 해제' }));
  expect(changed).toHaveBeenLastCalledWith(['other']);
  await userEvent.type(screen.getByRole('searchbox'), 'missing{Enter}');
  expect(submitted).not.toHaveBeenCalled();
  expect(screen.getByText(/표시할 항목이 없습니다/)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: '검색 결과 0개 선택' })).toBeDisabled();
  await userEvent.click(screen.getByRole('button', { name: '저장' }));
  expect(submitted).toHaveBeenCalledWith(['other']);
});
