import { copyBoth } from './clipboard';

const content = { text: '매장\t매출', html: '<table></table>' };
const given = (clipboard: unknown) =>
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: clipboard });
class Item {
  constructor(readonly forms: Record<string, Promise<Blob>>) {}
}
beforeEach(() => vi.stubGlobal('ClipboardItem', Item));
afterEach(() => {
  vi.unstubAllGlobals();
  given(undefined);
});

test('both forms are asked for at once, while their content is still being made', async () => {
  const write = vi.fn((items: Item[]) => Promise.all(Object.values(items[0].forms)));
  given({ write, writeText: vi.fn() });
  let made!: (value: typeof content) => void;
  const done = copyBoth(new Promise((resolve) => (made = resolve)));
  expect(write).toHaveBeenCalledTimes(1);
  made(content);
  await done;
  const { forms } = write.mock.calls[0][0][0];
  const html = await forms['text/html'];
  expect(html.type).toBe('text/html');
  expect(await html.text()).toBe(content.html);
  expect(await (await forms['text/plain']).text()).toBe(content.text);
});

test.each([
  ['refuses the pair', { write: () => Promise.reject(new Error('no')) }, true],
  ['has no write', {}, true],
  ['has no ClipboardItem', { write: vi.fn() }, false],
])('the plain text is written where the browser %s', async (_, clipboard, item) => {
  if (!item) vi.stubGlobal('ClipboardItem', undefined);
  const writeText = vi.fn(() => Promise.resolve());
  given({ ...clipboard, writeText });
  await copyBoth(Promise.resolve(content));
  expect(writeText).toHaveBeenCalledWith(content.text);
});

test('nothing written is a failure, never a success', async () => {
  await expect(copyBoth(Promise.resolve(content))).rejects.toThrow();
  given({ writeText: () => Promise.reject(new Error('denied')) });
  await expect(copyBoth(Promise.resolve(content))).rejects.toThrow('denied');
  given({ write: vi.fn(() => Promise.reject(new Error('no'))), writeText: vi.fn() });
  await expect(copyBoth(Promise.reject(new Error('not made')))).rejects.toThrow('not made');
});
