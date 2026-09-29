import { expect, test } from 'vitest';
import { returnTo } from './auth';

test('the sign-in comes back to the address it began at, query and hash included', () => {
  for (const to of ['/', '/projects/p1', '/projects/p1?open=knowledge&version=3#q2']) {
    expect(returnTo({ returnTo: to }), to).toBe(to);
  }
});

test('the sign-in never leads to another origin, however the address is written', () => {
  for (const to of [
    '//evil.example/x',
    '/\\evil.example/x',
    '/\t/evil.example/x',
    '/\n/evil.example',
    '\\\\evil.example',
    'https://evil.example/',
    'javascript:alert(1)',
    'projects/p1',
    '',
  ]) {
    expect(returnTo({ returnTo: to }), JSON.stringify(to)).toBe('/');
  }
  for (const state of [undefined, null, {}, { returnTo: 42 }, 'x']) {
    expect(returnTo(state)).toBe('/');
  }
});
