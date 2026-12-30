import type { Note } from '../../lib/notes';
import type { Answer } from '../../lib/questions';

/**
 * Where a note stands among an answer's notes: what to check before relying on the figure,
 * how it was counted, or what was done on the way to it.
 */
export type NoteGroup = 'check' | 'how' | 'record';

/** By code, the first that holds. A code this screen does not know says how it was counted. */
export const NOTE_GROUPS: readonly (readonly [NoteGroup, readonly RegExp[]])[] = [
  // Another try, what the model was sent, which partitions were opened: none of it changes
  // how the figure is read.
  [
    'record',
    [
      /^answer\.(catalog_|retried)/,
      /^(sent_back|fallthrough)\./,
      /^scan\.(all_partitions|no_newest)$/,
      /^period\.(partition_lag|lag_unmeasured)$/,
      /^over\.table_ignored$/,
    ],
  ],
  // Said among the ones to check below, but of the person's own choice or how it is laid out.
  [
    'how',
    [
      /^scope\.default_filter_(picked|chosen)_all$/,
      /^figure\.repeated_/,
      /^service\.each$/,
      /^document\.rows_every$/,
    ],
  ],
  // The figure may not be what was asked: the data does not hold all of it, something was
  // assumed or is not approved yet, rows were left out that the question did not name, or a
  // check did not hold.
  [
    'check',
    [
      /^(answer|cost|document|documents|empty|figure|metric|scope|service|source|told|word)\./,
      /^one_row\.(once_per_group|unordered)$/,
      /^groups\.(other_identifier|lookback_only)/,
      /^sense\.(current_rows|no_time|undated|event_period|state_newest|snapshot_state)$/,
      /^measure\.(last_activity_past|namesake_period)$/,
      /^condition\.(entries|holders)$/,
      /^rows\.(excluded|inherited|hidden_rule)$/,
      /^roster\.(never_named|unlisted)$/,
      /^join\.parent_repeats$/,
      /^defined\.(empty|data_ends|unlisted|undated|unplaced)$/,
      /^rows_in\.(range_partial|partial|period_partial|latest|undated|no_subject)$/,
      /^membership\.(overlap|unclassified|subset_totals)$/,
      /^near\.no_place$/,
      /^period\.(data_year|recent_default|covered_until|unstated|unheld|snapshot)$/,
      /^period\.(no_data|no_data_before|counted_to_data|data_clock|whole|latest)$/,
      /^period\.(late_rows|partition_other)$/,
      /^across\.figures_unmet$/,
      /^compare\.(unknown|none_kept)$/,
      /^thing\.unknown$/,
      /^table\.(alike|default_scope|combined_days|partition_part)$/,
      /^held\.(changed|otherwise|same_rows)$/,
      /^filter\.(shared_name|value_unnamed)$/,
      /^scan\.(lag|lag_unmeasured)$/,
    ],
  ],
];

export const noteGroup = ({ code }: Pick<Note, 'code'>): NoteGroup =>
  NOTE_GROUPS.find(([, codes]) => codes.some((one) => one.test(code)))?.[0] ?? 'how';

/** What an answer says is to be checked before its figures are relied on. */
export const checksOf = (answer: Pick<Answer, 'notes'> | null | undefined): Note[] =>
  (answer?.notes ?? []).filter((note) => noteGroup(note) === 'check');
