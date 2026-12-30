import { expect, test } from 'vitest';
import korean from '../../i18n/locales/ko/notes';
import { NOTE_GROUPS, noteGroup, type NoteGroup } from './note-group';

const codes = (words: object, head = ''): string[] =>
  Object.entries(words).flatMap(([key, said]) =>
    typeof said === 'string' ? [head + key] : codes(said as object, `${head}${key}.`),
  );
const known = codes(korean);

test.each<[NoteGroup, string[]]>([
  [
    'check',
    [
      // The data does not hold all that was asked.
      'period.covered_until',
      'rows_in.range_partial',
      'empty.after_newest',
      'answer.truncated',
      // Assumed, or not approved yet.
      'told.assumed',
      'word.read_as',
      'figure.document_definition_used',
      'figure.document_example_apart',
      'figure.document_left_open',
      'document.route',
      'period.recent_default',
      // Left out though the question did not name it.
      'rows.excluded',
      'roster.never_named',
      'scope.default_filter',
      'answer.figure_left_out',
      'thing.unknown',
      // A check that did not hold.
      'told.value_unheld',
      'figure.rows_left_out',
    ],
  ],
  [
    'how',
    [
      'period.range',
      'period.on',
      'join.selected',
      'filter.null_kept',
      'measure.expression',
      'expression.undefined',
      'rank.rank',
      'roster.every_blank',
      'figure.repeated_once',
      'scope.default_filter_chosen_all',
    ],
  ],
  [
    'record',
    [
      'answer.catalog_linked',
      'answer.catalog_trimmed',
      'answer.retried',
      'answer.retried_compile',
      'sent_back.unkept',
      'scan.all_partitions',
    ],
  ],
])('%s', (group, examples) => {
  expect(examples.filter((code) => !known.includes(code))).toEqual([]);
  expect(examples.filter((code) => noteGroup({ code }) !== group)).toEqual([]);
});

test('no group waits for a note the server never says', () => {
  const idle = NOTE_GROUPS.flatMap(([, patterns]) => patterns).filter(
    (pattern) => !known.some((code) => pattern.test(code)),
  );
  expect(idle).toEqual([]);
});

test('a note this screen does not know is said, not folded away', () => {
  expect(noteGroup({ code: 'from.a.newer.server' })).toBe('how');
});
