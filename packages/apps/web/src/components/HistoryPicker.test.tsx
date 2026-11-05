import { fireEvent, render, screen } from '@testing-library/react';
import { HistoryPicker } from './HistoryPicker';

test.each([
  { isComposing: true, keyCode: 13 },
  { isComposing: false, keyCode: 229 },
])('confirming IME text does not select a history item (%j)', (composition) => {
  const onPick = vi.fn();
  render(
    <HistoryPicker
      items={Array.from({ length: 8 }, (_, i) => ({ id: String(i), title: `이력 ${i}` }))}
      value={null}
      onPick={onPick}
      labels={{
        history: '이력',
        current: (title) => title,
        find: '이력 찾기',
        none: '검색 결과 없음',
        empty: '이력 없음',
        count: '8개',
      }}
    />,
  );
  fireEvent.click(screen.getByRole('button', { name: '이력' }));
  const input = screen.getByRole('searchbox', { name: '이력 찾기' });
  fireEvent.change(input, { target: { value: '이력 3' } });
  fireEvent.keyDown(input, { key: 'Enter', ...composition });
  expect(onPick).not.toHaveBeenCalled();
  expect(input).toHaveValue('이력 3');
  fireEvent.keyDown(input, { key: 'Enter', isComposing: false, keyCode: 13 });
  expect(onPick).toHaveBeenCalledWith('3');
  expect(screen.queryByRole('searchbox')).toBeNull();
});
