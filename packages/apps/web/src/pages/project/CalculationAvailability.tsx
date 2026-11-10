import { CalendarRange } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { Answer } from '../../lib/questions';
import { sayNote, type Note } from '../../lib/notes';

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

export function CalculationAvailability({ answer }: { answer: Answer }) {
  const { t } = useTranslation('notes');
  const recounted = recountNote(answer);
  const notes = answer.notes.filter((note) =>
    ['period.no_data', 'period.no_data_before', 'period.covered_until'].includes(note.code),
  );
  if (recounted) notes.push(recounted);
  if (!notes.length) return null;
  return (
    <div className="answer-availability">
      <CalendarRange size={16} aria-hidden="true" />
      <div>
        {notes.map((note, index) => (
          <p key={index}>{sayNote(t, note)}</p>
        ))}
      </div>
    </div>
  );
}
