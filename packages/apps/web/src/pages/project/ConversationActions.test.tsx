import { render, screen } from '@testing-library/react';
import { expect, test, vi } from 'vitest';
import '../../i18n';
import { pressInSafari } from '../../test-safari';
import { ConversationActions } from './ConversationActions';

test.each(['rename', 'delete'] as const)(
  "%s answers a press in Safari, where the focus goes to what is around the menu's button",
  (which) => {
    const done = { rename: vi.fn(), delete: vi.fn() };
    render(
      // On a phone the conversations are in a drawer, and the drawer takes a focus.
      <div tabIndex={-1}>
        <ConversationActions title="8월 매출" onRename={done.rename} onDelete={done.delete} />
      </div>,
    );
    pressInSafari(screen.getByRole('button', { name: /8월 매출/ }));
    pressInSafari(screen.getAllByRole('menuitem')[which === 'rename' ? 0 : 1]);
    expect(done[which]).toHaveBeenCalledOnce();
    expect(screen.queryByRole('menu')).toBeNull();
  },
);
