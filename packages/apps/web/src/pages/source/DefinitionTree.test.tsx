import { render, screen } from '@testing-library/react';
import { expect, test } from 'vitest';
import i18n from '../../i18n';
import type { DefinitionStructure, KnowledgeSnapshot } from '../../lib/knowledge';
import { DefinitionTree } from './DefinitionTree';

const snapshot = {
  version: 3,
  tables: [{ id: 'db.film', name: 'film', label: '영화', columns: [] }],
  concepts: [],
  metrics: [],
  terms: [],
  individuals: [{ name: '역', synonyms: [] }],
  relation_types: [
    { name: '최근', label: '최근', parameter: { name: 'v', unit: 'day' } },
    { name: '거리', label: '거리', parameter: { name: 'v', unit: 'm' } },
    { name: '비율', label: '비율', parameter: { name: 'v', unit: 'percent' } },
  ],
} as unknown as KnowledgeSnapshot;
const bare: DefinitionStructure = { table: null, conditions: [], related_rows: [], unmapped: [] };

test('U03: a condition on a table the knowledge does not hold is drawn by its id', () => {
  render(
    <DefinitionTree
      name="x"
      structure={{
        ...bare,
        table: 'db.film',
        conditions: [{ table: 'db.gone', column: 'c', op: '=', value: '1' }],
        related_rows: [{ table: 'db.gone', conditions: [], absent: false }],
      }}
      snapshot={snapshot}
    />,
  );
  expect(screen.getByLabelText('x의 정의')).toHaveTextContent('db.gone · c = 1');
  // A new project holds no table at all.
  render(
    <DefinitionTree
      name="y"
      structure={{
        ...bare,
        table: 'db.film',
        conditions: [{ table: 'db.other', column: 'c', op: '=', value: '1' }],
      }}
      snapshot={{ ...snapshot, tables: [] }}
    />,
  );
  expect(screen.getByLabelText('y의 정의')).toHaveTextContent('db.other · c = 1');
});

test('U11: a value is said in its unit, in words and numbers of the reader’s language', async () => {
  const relations: DefinitionStructure['relations'] = [
    { relation: '최근', target_kind: 'individual', target: '역', value: 30, op: '<=' },
    { relation: '거리', target_kind: 'individual', target: '역', value: 2000, op: '>=' },
    { relation: '비율', target_kind: 'individual', target: '역', value: 10, op: '=' },
  ];
  const { unmount } = render(
    <DefinitionTree name="x" structure={{ ...bare, relations }} snapshot={snapshot} />,
  );
  const tree = screen.getByLabelText('x의 정의');
  expect(tree).toHaveTextContent('역 최근 30일 이내');
  expect(tree).toHaveTextContent('역 거리 2,000m 이상');
  expect(tree).toHaveTextContent('역 비율 10%');
  unmount();
  await i18n.changeLanguage('en');
  try {
    render(<DefinitionTree name="x" structure={{ ...bare, relations }} snapshot={snapshot} />);
    const said = screen.getByRole('group').textContent;
    expect(said).toContain('30 days');
    expect(said).toContain('2,000 m');
  } finally {
    await i18n.changeLanguage('ko');
  }
});

test('U13: the picture is a group named for its concept', () => {
  render(<DefinitionTree name="x" structure={bare} snapshot={snapshot} />);
  expect(screen.getByRole('group', { name: 'x의 정의' })).toBeInTheDocument();
});
