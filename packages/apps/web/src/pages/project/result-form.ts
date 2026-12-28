import type { ColumnFormat } from '../../lib/answer-columns';
import { relatedRecordsPopulation } from '../../lib/answer-population';
import { outcomeOfAnswer } from '../../lib/answer-quality';
import type { Answer } from '../../lib/questions';
import { recountNote } from './CalculationAvailability';

// What a period with no rows is said as (the answer's note codes).
export const NO_DATA_NOTES = ['period.no_data', 'period.no_data_before'];

/**
 * How one result is shown: decided once, for the card that draws it and the copy that
 * writes it. `beside`: the line beside it (its days hold no data, whose records it read)
 * says all there is, and nothing is drawn.
 */
export type ResultForm = 'unconfirmed' | 'beside' | 'empty' | 'figure' | 'figures' | 'rows';

export function resultForm(answer: Answer, formats: ColumnFormat[]): ResultForm {
  if (outcomeOfAnswer(answer) === 'unconfirmed' && !answer.rows.length) return 'unconfirmed';
  // A zero aggregate over unloaded days is not zero activity. The availability notice
  // carries this result; its SQL and exact stored rows remain available in the desk.
  if (
    answer.notes.some((note) => NO_DATA_NOTES.includes(note.code)) &&
    !recountNote(answer) &&
    answer.rows.every((row) => row.every((value) => value === null || Number(value) === 0))
  )
    return 'beside';
  if (!answer.rows.length) return relatedRecordsPopulation(answer) ? 'beside' : 'empty';
  if (answer.rows.length > 1) return 'rows';
  if (answer.columns.length === 1) return 'figure';
  // One row of a few measures and nothing else (two user counts, say): figures side by side,
  // not a table of one row whose every bar is full.
  return answer.columns.length <= 4 && formats.every((f) => f.kind === 'measure' && f.numeric)
    ? 'figures'
    : 'rows';
}
