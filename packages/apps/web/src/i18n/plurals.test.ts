import i18n from '.';

afterAll(() => i18n.changeLanguage('ko'));

test('one of a thing is counted in the singular in English', async () => {
  await i18n.changeLanguage('en');
  const said = (key: string, count: number) => i18n.t(key as never, { ns: 'review', count });

  expect(said('registry.alternatives', 1)).toBe('1 alternative');
  expect(said('registry.alternatives', 2)).toBe('2 alternatives');
  expect(said('worklist.relatedCount', 1)).toBe('1 related item');
  expect(said('selectionChanged', 1)).toMatch(/^1 selected proposal changed and was /);
});
