import { act, fireEvent } from '@testing-library/react';

/**
 * A press as Safari makes it: the button itself takes no focus. Before the click it goes to
 * the nearest thing around the button that takes one, or to nothing.
 */
export function pressInSafari(button: HTMLElement) {
  fireEvent.mouseDown(button);
  const around = button.parentElement?.closest<HTMLElement>('[tabindex]');
  act(() => {
    if (around) around.focus();
    else (document.activeElement as HTMLElement | null)?.blur();
  });
  fireEvent.mouseUp(button);
  fireEvent.click(button);
}
