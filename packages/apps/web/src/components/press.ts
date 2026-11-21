import type { KeyboardEvent } from 'react';

/** Enter or Space does what a click does: a drawn element (an SVG group) acting as a
 * button. */
export const onPress =
  (action: () => void) =>
  (event: KeyboardEvent): void => {
    if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault();
      action();
    }
  };

/** What makes a drawn element a button: picked by a click, Tab and Enter or Space, and
 * named to a reader. */
export const pressable = (action: () => void, label: string) => ({
  role: 'button' as const,
  tabIndex: 0,
  'aria-label': label,
  onClick: action,
  onKeyDown: onPress(action),
});
