import { CalendarRange, Filter, Info, RotateCcw, Sparkles } from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Dialog } from '../../components/Dialog';
import { sayNote, type Note } from '../../lib/notes';

/** What a note is about, by its code: when, which rows, how the question was read, a retry. */
export type NoteFamily = 'time' | 'rows' | 'reading' | 'retry' | 'other';

const TIME = [
  'period',
  'periods',
  'during',
  'window',
  'between',
  'later',
  'date',
  'span',
  'relative',
  'shift',
  'over',
];
const ROWS = [
  'defined',
  'filter',
  'presence',
  'membership',
  'rows',
  'rows_in',
  'empty',
  'top',
  'groups',
  'scan',
];

export function noteFamily(note: Note): NoteFamily {
  const head = note.code.split('.')[0];
  if (note.code.startsWith('answer.retr')) return 'retry';
  if (TIME.includes(head)) return 'time';
  if (ROWS.includes(head)) return 'rows';
  if (head === 'text') return 'reading';
  return 'other';
}

const ICON: Record<NoteFamily, LucideIcon> = {
  time: CalendarRange,
  rows: Filter,
  reading: Sparkles,
  retry: RotateCcw,
  other: Info,
};

/**
 * How an answer was read and counted, kept out of the way of the answer: a button that
 * says how many there are, opening them in a window of their own (the thread does not
 * grow or scroll for them), each marked by what it is about. The window closes on
 * Escape or its close button, and the focus goes back to the button.
 */
/** `compact`: the icon and count only, as one item of an answer's secondary row. */
export function AnswerNotes({ notes, compact = false }: { notes: Note[]; compact?: boolean }) {
  const { t } = useTranslation('project');
  const { t: tn } = useTranslation('notes');
  const [open, setOpen] = useState(false);
  if (!notes.length) return null;
  return (
    <>
      <button
        type="button"
        className="answer-notes-toggle"
        aria-label={t('answer.notes', { count: notes.length })}
        aria-haspopup="dialog"
        title={compact ? t('answer.notes', { count: notes.length }) : undefined}
        data-compact={compact || undefined}
        onClick={() => setOpen(true)}
      >
        <Info size={14} aria-hidden="true" />
        {!compact && <span>{t('answer.notesLabel')}</span>}
        <span className="answer-notes-count" aria-hidden="true">
          {notes.length}
        </span>
      </button>
      <Dialog
        open={open}
        title={t('answer.notesTitle')}
        onClose={() => setOpen(false)}
        className="answer-notes-dialog"
      >
        <ol className="answer-notes-list">
          {notes.map((note, i) => {
            const family = noteFamily(note);
            const Icon = ICON[family];
            return (
              <li key={i} data-family={family} style={{ ['--i' as string]: i }}>
                <span className="answer-note-mark" aria-hidden="true">
                  <Icon size={13} />
                </span>
                <span>{sayNote(tn, note)}</span>
              </li>
            );
          })}
        </ol>
      </Dialog>
    </>
  );
}
