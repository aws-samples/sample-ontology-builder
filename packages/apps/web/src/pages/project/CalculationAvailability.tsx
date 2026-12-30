import { CalendarRange } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { Answer } from '../../lib/questions';
import { sayNote, type Note } from '../../lib/notes';
import { WholeDates } from './WholeDates';

export function recountNote(answer: Answer): Note | undefined {
  const recorded = (note: Note) =>
    typeof note.params.start === 'string' &&
    Boolean(note.params.start.trim()) &&
    typeof note.params.end === 'string' &&
    Boolean(note.params.end.trim());
  return (
    answer.notes.find((note) => note.code === 'period.counted_to_data' && recorded(note)) ??
    answer.notes.find((note) => note.code === 'period.data_clock' && recorded(note))
  );
}

/** The days a plan counted: what the data holds of those asked for, else those themselves. */
export function countedPeriod(answer: Answer): { start: string; end: string } | null {
  const { start, end } = recountNote(answer)?.params ?? answer.spec?.period ?? {};
  return typeof start === 'string' && typeof end === 'string' ? { start, end } : null;
}

/** What of the period asked for the data holds, and the period counted instead, if any. */
export function availabilityNotes(answer: Answer): Note[] {
  const recounted = recountNote(answer);
  const notes = answer.notes.filter((note) =>
    ['period.no_data', 'period.no_data_before', 'period.covered_until'].includes(note.code),
  );
  return recounted ? [...notes, recounted] : notes;
}

export function CalculationAvailability({ answer }: { answer: Answer }) {
  const { t } = useTranslation('notes');
  const notes = availabilityNotes(answer);
  if (!notes.length) return null;
  return (
    <div className="answer-availability">
      <CalendarRange size={16} aria-hidden="true" />
      <div>
        {notes.map((note, index) => (
          <p key={index}>
            <WholeDates text={sayNote(t, note)} />
          </p>
        ))}
      </div>
    </div>
  );
}
