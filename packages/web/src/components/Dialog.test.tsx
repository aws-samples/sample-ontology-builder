import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { vi } from 'vitest';
import { Dialog } from './Dialog';

test('closing a dialog opened inside another leaves the outer one open', async () => {
  const outerClosed = vi.fn();
  function Nested() {
    const [inner, setInner] = useState(true);
    return (
      <Dialog open title="바깥" onClose={outerClosed}>
        <Dialog open={inner} title="안쪽" onClose={() => setInner(false)}>
          <p>안</p>
        </Dialog>
      </Dialog>
    );
  }
  render(<Nested />);
  const [, innerClose] = screen.getAllByRole('button', { name: '닫기' });
  await userEvent.click(innerClose);
  expect(outerClosed).not.toHaveBeenCalled();
});
