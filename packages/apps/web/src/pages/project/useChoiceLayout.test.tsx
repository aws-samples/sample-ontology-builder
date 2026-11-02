import { render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { useChoiceLayout } from './useChoiceLayout';

function Choice({ active, enabled = true }: { active: string; enabled?: boolean }) {
  const attach = useChoiceLayout(active, enabled);
  return (
    <div className="question-thread" style={{ scrollPaddingTop: 16, scrollPaddingBottom: 16 }}>
      <section ref={attach} className="scope-selection">
        <div className="scope-selection-tabs">
          <button type="button" role="tab">
            Review
          </button>
        </div>
        <div className="scope-selection-panel" role="tabpanel">
          {active}
        </div>
        <footer className="scope-selection-footer">
          <button type="button">Continue</button>
        </footer>
      </section>
    </div>
  );
}

beforeEach(() => {
  vi.spyOn(window, 'requestAnimationFrame').mockReturnValue(1);
  vi.spyOn(window, 'cancelAnimationFrame').mockImplementation(() => {});
  vi.spyOn(Element.prototype, 'clientHeight', 'get').mockImplementation(function (this: Element) {
    return this.classList.contains('question-thread') ? 224 : 0;
  });
  vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function (this: Element) {
    if (this.classList.contains('question-thread')) return new DOMRect(0, 20, 390, 224);
    const thread = this.closest('.question-thread');
    const top = 75 - (thread?.scrollTop ?? 0);
    if (this.classList.contains('scope-selection')) return new DOMRect(0, top, 390, 370);
    if (this.classList.contains('scope-selection-panel'))
      return new DOMRect(0, top + 200, 390, 120);
    if (this.classList.contains('scope-selection-footer'))
      return new DOMRect(0, top + 320, 390, 50);
    if (this.getAttribute('role') === 'tab') return new DOMRect(0, top + 144, 90, 40);
    if (this.closest('footer')) return new DOMRect(200, top + 325, 90, 40);
    return new DOMRect();
  });
});

afterEach(() => vi.restoreAllMocks());

test('revealing review controls does not scroll the focused tab above a short conversation', () => {
  const { container, rerender } = render(<Choice active="one" />);
  const thread = container.querySelector<HTMLElement>('.question-thread')!;
  thread.scrollTop = 180;
  const tab = screen.getByRole('tab');
  tab.focus();
  rerender(<Choice active="review" />);
  expect(tab).toHaveFocus();
  expect(tab.getBoundingClientRect().top).toBeGreaterThanOrEqual(
    thread.getBoundingClientRect().top,
  );
  expect(
    screen.getByRole('button', { name: 'Continue' }).getBoundingClientRect().bottom,
  ).toBeLessThanOrEqual(thread.getBoundingClientRect().bottom);
});

test('submitted content releases its fixed layout and preserves ordinary document flow', () => {
  const { container, rerender } = render(<Choice active="one" />);
  const card = container.querySelector<HTMLElement>('.scope-selection')!;
  expect(card).toHaveAttribute('data-choice-layout');
  expect(card.style.getPropertyValue('--choice-layout-height')).not.toBe('');
  rerender(<Choice active="one" enabled={false} />);
  expect(card).not.toHaveAttribute('data-choice-layout');
  expect(card.style.getPropertyValue('--choice-layout-height')).toBe('');
});

test('content growth and shrinkage update wheel containment without changing the active item', async () => {
  let contentHeight = 100;
  vi.spyOn(Element.prototype, 'clientHeight', 'get').mockImplementation(function (this: Element) {
    return this.classList.contains('question-thread') ? 224 : 120;
  });
  vi.spyOn(Element.prototype, 'scrollHeight', 'get').mockImplementation(function (this: Element) {
    return this.classList.contains('scope-selection-panel') ? contentHeight : 0;
  });
  const { container, rerender } = render(<Choice active="one" />);
  const panel = container.querySelector<HTMLElement>('.scope-selection-panel')!;
  expect(panel).not.toHaveAttribute('data-choice-scrollable');

  const input = document.createElement('textarea');
  contentHeight = 300;
  panel.append(input);
  await waitFor(() => expect(panel).toHaveAttribute('data-choice-scrollable'));

  contentHeight = 100;
  input.remove();
  await waitFor(() => expect(panel).not.toHaveAttribute('data-choice-scrollable'));

  contentHeight = 300;
  panel.append(input);
  await waitFor(() => expect(panel).toHaveAttribute('data-choice-scrollable'));
  rerender(<Choice active="one" enabled={false} />);
  expect(panel).not.toHaveAttribute('data-choice-scrollable');
});
