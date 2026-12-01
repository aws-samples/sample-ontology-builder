test('a named thing reads in the screen language beside its own name, a type only translated', async () => {
  const { nodeText } = await import('./unified-concept-graph');
  const { default: i18n } = await import('../i18n');
  await i18n.changeLanguage('en');
  expect(
    nodeText({ kind: 'entity', label: '매출', properties: { 'label@en': 'Revenue' } }).label,
  ).toBe('Revenue (매출)');
  expect(
    nodeText({ kind: 'concept', label: '지표', properties: { 'label@en': 'Metric' } }).label,
  ).toBe('Metric');
  // A code the translator kept as written is shown once.
  expect(
    nodeText({ kind: 'entity', label: 'OPS-2026-03', properties: { 'label@en': 'OPS-2026-03' } })
      .label,
  ).toBe('OPS-2026-03');
  await i18n.changeLanguage('ko');
});
