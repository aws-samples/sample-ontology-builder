import { fireEvent, render, screen } from '@testing-library/react';
import { pressInSafari } from '../test-safari';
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

test('an item answers a press in Safari, which gives its button no focus', () => {
  const onPick = vi.fn();
  render(
    // The window the picker stands in takes a focus, as a dialog does.
    <div tabIndex={-1}>
      <HistoryPicker
        items={['1', '2'].map((id) => ({ id, title: `이력 ${id}` }))}
        value="1"
        onPick={onPick}
        labels={{
          history: '이력',
          current: (title) => `이력: ${title}`,
          find: '이력 찾기',
          none: '검색 결과 없음',
          empty: '이력 없음',
          count: '2개',
        }}
      />
    </div>,
  );
  const control = screen.getByRole('button', { name: '이력: 이력 1' });
  pressInSafari(control);
  pressInSafari(screen.getByRole('button', { name: '이력 2' }));
  expect(onPick).toHaveBeenCalledWith('2');

  // The control's second press closes what the first opened, and so does one elsewhere.
  pressInSafari(control);
  pressInSafari(control);
  expect(control).toHaveAttribute('aria-expanded', 'false');
  pressInSafari(control);
  expect(control).toHaveAttribute('aria-expanded', 'true');
  pressInSafari(document.body);
  expect(control).toHaveAttribute('aria-expanded', 'false');
});
