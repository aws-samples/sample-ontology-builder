import { afterEach, expect, test } from 'vitest';
import i18n from '../i18n';
import { pickKept, pickText } from './display-text';

afterEach(async () => {
  await i18n.changeLanguage('ko');
});

const kept = {
  base: 'ko',
  forms: { en: { label: 'Active vendor', description: 'A vendor with an approved order' } },
  languages: { en: 'ready' as const, ja: 'preparing' as const },
};
const own = { label: '활성 거래처', description: '승인된 주문이 있는 거래처' };

test('the base language reads its own words', () => {
  expect(pickKept(own, kept, 'ko')).toMatchObject({ ...own, state: 'base', language: 'ko' });
});

test('a prepared language reads its kept words', () => {
  expect(pickKept(own, kept, 'en')).toMatchObject({
    label: 'Active vendor',
    description: 'A vendor with an approved order',
    state: 'ready',
    language: 'en',
  });
});

test('a language still preparing shows the own words, marked as such', () => {
  // Never passed off as Japanese: the state says the base words are shown.
  expect(pickKept(own, kept, 'ja')).toMatchObject({ ...own, state: 'preparing', language: 'ko' });
});

test('a kept form is read whatever the readiness; a language not offered is unmarked', () => {
  const ko = { ...kept, languages: {} };
  expect(pickKept(own, ko, 'en').state).toBe('ready');
  expect(pickKept(own, { base: 'ko', forms: {}, languages: {} }, 'ja').state).toBe('base');
});

test('without a language given, the screen language picks; changing it asks nothing', async () => {
  // A lookup over what is held: the same object read again after the switch.
  await i18n.changeLanguage('en');
  expect(pickKept(own, kept).label).toBe('Active vendor');
  await i18n.changeLanguage('ko');
  expect(pickKept(own, kept).label).toBe('활성 거래처');
});

test('a snapshot item without readiness falls back to its own words', () => {
  const item = { label: 'Sales', forms: { ja: { label: '売上' } } };
  expect(pickText(item, 'ja')).toMatchObject({ label: '売上', state: 'ready' });
  expect(pickText(item, 'en')).toMatchObject({ label: 'Sales', state: 'base' });
});
