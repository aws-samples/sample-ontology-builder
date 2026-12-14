import { expect, test } from 'vitest';
import { passwordField } from './connections';

test('a new DB user password goes as UTF-8, base64url, unpadded: no form encoding changes it', () => {
  // `-` and `_` of the URL-safe alphabet, a form's escapes, and UTF-8 beyond ASCII.
  for (const password of ['s3cret-pw', '?>~', '???', "Pä$$ w0rd+/=&%'한"]) {
    const field = passwordField(password);
    expect(field).toMatch(/^[A-Za-z0-9_-]+$/);
    expect(new URLSearchParams({ password: field }).toString()).toBe(`password=${field}`);
    const binary = atob(field.replace(/-/g, '+').replace(/_/g, '/'));
    const bytes = Uint8Array.from(binary, (c) => c.charCodeAt(0));
    expect(new TextDecoder().decode(bytes)).toBe(password);
  }
  expect(passwordField('?>~')).toBe('Pz5-');
  expect(passwordField('???')).toBe('Pz8_');
});
