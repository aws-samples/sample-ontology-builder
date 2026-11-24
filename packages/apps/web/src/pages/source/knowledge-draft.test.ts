import type { Change } from '../../lib/knowledge';
import {
  baseShown,
  beginOn,
  draftedTerm,
  emptyDraft,
  isQueued,
  movedOn,
  parseSavedDraft,
  withChange,
  withChangeAt,
  withoutChange,
} from './knowledge-draft';

const one: Change = { kind: 'term.remove', term: 'a' };
const two: Change = { kind: 'term.remove', term: 'b' };

test('a kept draft is read back with its version; a bare list has none known', () => {
  expect(parseSavedDraft(JSON.stringify({ base: 3, changes: [one] }))).toEqual({
    base: 3,
    changes: [one],
  });
  expect(parseSavedDraft(JSON.stringify({ changes: [one] }))).toEqual({
    base: null,
    changes: [one],
  });
  expect(parseSavedDraft(JSON.stringify([one]))).toEqual({ base: -1, changes: [one] });
});

test('nothing kept, or nothing readable, is no draft', () => {
  expect(parseSavedDraft(null)).toEqual(emptyDraft());
  expect(parseSavedDraft('{not json')).toEqual(emptyDraft());
  expect(parseSavedDraft(JSON.stringify({ base: 1 }))).toEqual(emptyDraft());
});

test('the version is recorded once; the last change taken out leaves no draft', () => {
  const begun = beginOn(withChange(emptyDraft(), one), 4);
  expect(begun).toEqual({ base: 4, changes: [one] });
  expect(beginOn(begun, 5)).toBe(begun);
  const both = withChange(begun, two);
  expect(withoutChange(both, 0)).toEqual({ base: 4, changes: [two] });
  expect(withoutChange(withoutChange(both, 0), 0)).toEqual(emptyDraft());
});

test('a draft begun on another version has moved; an unknown version is a question mark', () => {
  expect(movedOn(null, 4)).toBe(false);
  expect(movedOn(undefined, 4)).toBe(false);
  expect(movedOn(4, 4)).toBe(false);
  expect(movedOn(3, 4)).toBe(true);
  expect(baseShown(3)).toBe('v3');
  expect(baseShown(-1)).toBe('?');
});

test('a change is queued when the very same change is in the draft', () => {
  expect(isQueued([one], { kind: 'term.remove', term: 'a' })).toBe(true);
  expect(isQueued([one], two)).toBe(false);
});

test('accept, keep and edit are exclusive choices and undo removes the entire decision', async () => {
  const { withoutDecision } = await import('./knowledge-draft');
  const accepted = withChange(emptyDraft(), { kind: 'proposal.accept', metric: 'm' }, 'proposal-1');
  const kept = withChange(accepted, { kind: 'proposal.reject', metric: 'm' }, 'proposal-1');
  expect(kept.changes).toEqual([{ kind: 'proposal.reject', metric: 'm' }]);
  const edited = withChange(kept, { kind: 'metric.update', metric: 'm', label: 'Correct unit' });
  expect(edited.changes).toEqual([{ kind: 'metric.update', metric: 'm', label: 'Correct unit' }]);
  expect(withoutDecision(edited, 'metric:m')).toEqual(emptyDraft());
});

test('a changed proposal cannot be accepted using an earlier content fingerprint', async () => {
  const { staleDecisions } = await import('./knowledge-draft');
  const { proposalFingerprint } = await import('../../lib/knowledge');
  const metric = {
    id: 'm',
    table: 't',
    label: 'Count',
    aggregation: 'count',
    target_column: null,
    filters: [],
    proposed: { label: 'Rows', aggregation: 'count', filters: [] },
  };
  const proposal = {
    kind: 'metric',
    metric,
    table: undefined,
  } as unknown as import('../../lib/knowledge').Proposal;
  const snapshot = {
    version: 1,
    tables: [],
    metrics: [metric],
  } as unknown as import('../../lib/knowledge').KnowledgeSnapshot;
  const draft = withChange(
    emptyDraft(),
    { kind: 'proposal.accept', metric: 'm' },
    proposalFingerprint(proposal),
  );
  expect(staleDecisions(draft, snapshot)).toEqual([]);
  const revised = {
    ...snapshot,
    metrics: [{ ...metric, proposed: { ...metric.proposed, aggregation: 'count_distinct' } }],
  } as unknown as import('../../lib/knowledge').KnowledgeSnapshot;
  expect(staleDecisions(draft, revised)).toEqual(['metric:m']);
});

test('a change replaced keeps its place; the latest version of a term in the draft is found', () => {
  const term = (meaning: string) =>
    ({
      kind: 'term.add',
      term: {
        term: '역세권',
        meaning,
        synonyms: [],
        refers: [],
        source: '',
        added_by: '',
        added_at: '',
      },
    }) as Change;
  const draft = { base: 3, changes: [term('first'), one, term('second'), two] };
  expect(draftedTerm(draft.changes, '역세권')).toMatchObject({
    index: 2,
    term: { meaning: 'second' },
  });
  expect(draftedTerm(draft.changes, '없는 것')).toBeUndefined();
  expect(withChangeAt(draft, 2, term('third'))).toEqual({
    base: 3,
    changes: [term('first'), one, term('third'), two],
  });
  expect(withChangeAt(draft, 9, term('third'))).toBe(draft);
  // U10: found whatever its case; replaced by several, those it needs first, in its place.
  expect(draftedTerm(draft.changes, ' 역세권 ')).toMatchObject({ index: 2 });
  expect(withChangeAt(draft, 2, [one, term('third')])).toEqual({
    base: 3,
    changes: [term('first'), one, one, term('third'), two],
  });
});

test('each change comes after what it needs, the order otherwise kept (review N08)', async () => {
  const { inDependencyOrder } = await import('./knowledge-draft');
  const term = (name: string, uses: string[] = []): Change =>
    ({
      kind: 'term.add',
      term: {
        term: name,
        meaning: name,
        synonyms: [],
        refers: [],
        source: 'person',
        added_by: '',
        added_at: '2026-11-25T00:00:00Z',
        structure: { table: null, conditions: [], related_rows: [], unmapped: [], uses },
      },
    }) as Change;
  // 좋은 영화 defined again in its place, now made of 고가 영화 drafted after it.
  const order = inDependencyOrder([
    term('다른 것'),
    term('좋은 영화', ['고가 영화']),
    term('고가 영화'),
  ]).map((c) => (c.kind === 'term.add' ? c.term.term : c.kind));
  expect(order).toEqual(['다른 것', '고가 영화', '좋은 영화']);
  // Already in order, as it was.
  const kept = [term('고가 영화'), term('좋은 영화', ['고가 영화'])];
  expect(inDependencyOrder(kept)).toEqual(kept);
});

test('a definition related to a concept drafted after it comes after that concept (review M08)', async () => {
  const { inDependencyOrder } = await import('./knowledge-draft');
  const near = {
    kind: 'term.add',
    term: {
      term: '매장 근처',
      meaning: '',
      synonyms: [],
      refers: [],
      source: 'person',
      added_by: '',
      added_at: '2026-11-25T00:00:00Z',
      structure: {
        table: null,
        conditions: [],
        related_rows: [],
        unmapped: [],
        relations: [{ relation: '근처', target_kind: 'concept', target: 'store' }],
      },
    },
  } as Change;
  const store = { kind: 'concept.add', name: 'store', label: '매장', synonyms: [] } as Change;
  expect(inDependencyOrder([near, store])).toEqual([store, near]);
});
