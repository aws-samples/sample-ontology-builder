import { afterEach, expect, test, vi } from 'vitest';
import i18n from 'i18next';
import { LANGUAGE_COOKIE, ready, rememberLanguage } from '.';

afterEach(() => vi.restoreAllMocks());

function written() {
  const writes: string[] = [];
  vi.spyOn(document, 'cookie', 'set').mockImplementation((value: string) => {
    writes.push(value);
  });
  return writes;
}

test('the chosen language is kept in the cookie the MCP sign-in pages read', async () => {
  await ready;
  const writes = written();
  await i18n.changeLanguage('ja');
  expect(writes).toContain(`${LANGUAGE_COOKIE}=ja; Path=/; Secure; SameSite=Lax; Max-Age=31536000`);
});

test('a regional tag keeps its language, and a language the pages lack is not written', () => {
  const writes = written();
  rememberLanguage('ko-KR');
  rememberLanguage('fr');
  expect(writes).toEqual([`${LANGUAGE_COOKIE}=ko; Path=/; Secure; SameSite=Lax; Max-Age=31536000`]);
});
