import { originOf } from './useProjectWindows';

test('the sources window grows from the middle of what was clicked', () => {
  const rect = { x: 100, y: 50, width: 40, height: 20 } as DOMRect;
  expect(originOf(rect)).toEqual({
    '--source-entry-x': `${120 - window.innerWidth / 2}px`,
    '--source-entry-y': `${60 - window.innerHeight / 2}px`,
  });
});
