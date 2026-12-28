import { CircleAlert, Scale } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { Answer } from '../../lib/questions';
import { sayNote, type Note } from '../../lib/notes';
import { WholeDates } from './WholeDates';

// What an answer rests on that the reader must see beside its figures, not only in its
// notes: a proposal the person agreed to, computed with as this analysis's assumption
// (told.assumed), a word of theirs no knowledge defines, read by a guess and not asked back
// (word.read_as) or by what the documents, the data or the conversation say of it
// (word.read_by), and a figure left out for want of what no one gave
// (answer.figure_left_out), so a partial answer never reads as complete.
export const ASSUMED = 'told.assumed';
export const READ_AS = 'word.read_as';
export const READ_BY = 'word.read_by';
export const LEFT_OUT = 'answer.figure_left_out';

export const assumedNotes = (answer: Answer): Note[] =>
  answer.notes.filter((note) => [ASSUMED, READ_AS, READ_BY].includes(note.code));
export const leftOutNotes = (answer: Answer): Note[] =>
  answer.notes.filter((note) => note.code === LEFT_OUT);

export function AnswerAssumptions({ answer }: { answer: Answer }) {
  const { t } = useTranslation('notes');
  const assumed = assumedNotes(answer);
  const leftOut = leftOutNotes(answer);
  if (!assumed.length && !leftOut.length) return null;
  return (
    <>
      {assumed.length > 0 && (
        <div className="answer-assumption">
          <Scale size={16} aria-hidden="true" />
          <div>
            {assumed.map((note, index) => (
              <p key={index}>
                <WholeDates text={sayNote(t, note)} />
              </p>
            ))}
          </div>
        </div>
      )}
      {leftOut.length > 0 && (
        <div className="answer-assumption answer-left-out" role="note">
          <CircleAlert size={16} aria-hidden="true" />
          <div>
            {leftOut.map((note, index) => (
              <p key={index}>
                <WholeDates text={sayNote(t, note)} />
              </p>
            ))}
          </div>
        </div>
      )}
    </>
  );
}
