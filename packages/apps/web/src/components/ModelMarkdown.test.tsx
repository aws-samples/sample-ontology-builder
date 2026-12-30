import { render } from '@testing-library/react';
import { expect, test, vi } from 'vitest';

test('words come drawn at once where the parser is here already, as written until then', async () => {
  vi.resetModules();
  const { ModelMarkdown, markdownReader } = await import('./ModelMarkdown');
  const written = render(<ModelMarkdown text="**12명**입니다" />).container;
  expect(written.querySelector('.model-md-waiting')).toHaveTextContent('**12명**입니다');
  await markdownReader();
  const drawn = render(<ModelMarkdown text="**12명**입니다" />).container;
  expect(drawn.querySelector('.model-md-waiting')).toBeNull();
  expect(drawn.querySelector('strong')).toHaveTextContent('12명');
});
