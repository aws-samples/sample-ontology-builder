import { createEvent, fireEvent, render, screen } from '@testing-library/react';
import { useState } from 'react';
import { expect, test, vi } from 'vitest';
import '../../i18n';
import { OwnWordsField } from './OwnWordsField';

const written = (onSend?: () => void) => {
  function Field() {
    const [text, setText] = useState('1번은 매장 코드로 해 주세요.');
    return <OwnWordsField rows={2} label="뜻" text={text} onChange={setText} onSend={onSend} />;
  }
  render(<Field />);
  return screen.getByRole('textbox', { name: '뜻' });
};

/** A key pressed, and whether the field kept it from its usual effect. */
const press = (field: HTMLElement, init: KeyboardEventInit) => {
  const event = createEvent.keyDown(field, init);
  fireEvent(field, event);
  return event.defaultPrevented;
};

test('Enter sends; with Shift it only begins a new line', () => {
  const onSend = vi.fn();
  const field = written(onSend);
  expect(press(field, { key: 'Enter', shiftKey: true })).toBe(false);
  expect(onSend).not.toHaveBeenCalled();
  expect(press(field, { key: 'Enter' })).toBe(true);
  expect(onSend).toHaveBeenCalledTimes(1);
});

test('the Enter that ends a word still being composed does not send, in Safari either', () => {
  const onSend = vi.fn();
  const field = written(onSend);
  expect(press(field, { key: 'Enter', isComposing: true })).toBe(false);
  expect(press(field, { key: 'Enter', keyCode: 229 })).toBe(false);
  expect(onSend).not.toHaveBeenCalled();
});

test('where the answers are sent together Enter only begins a new line', () => {
  expect(press(written(), { key: 'Enter' })).toBe(false);
});

test('the field stands on its own words, and on the hint before there are any', () => {
  const field = written();
  expect(field.parentElement).toHaveAttribute('data-text', '1번은 매장 코드로 해 주세요.');
  fireEvent.change(field, { target: { value: 'a\nb\n' } });
  expect(field.parentElement).toHaveAttribute('data-text', 'a\nb\n');
  render(<OwnWordsField rows={2} label="empty" hint="문장으로" text="" onChange={() => {}} />);
  expect(screen.getByPlaceholderText('문장으로').parentElement).toHaveAttribute(
    'data-text',
    '문장으로',
  );
});
