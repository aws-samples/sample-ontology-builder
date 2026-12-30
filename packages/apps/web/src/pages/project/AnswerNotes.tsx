import { CalendarRange, ChevronDown, Filter, Info, RotateCcw, Sparkles } from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import { useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Dialog } from '../../components/Dialog';
import i18n from '../../i18n';
import { sayNote, type Note } from '../../lib/notes';
import { noteGroup, type NoteGroup } from './note-group';
import { WholeDates } from './WholeDates';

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
  'thing',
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

// Two notes the server also sends as plain text: said in the reader's language by their code.
const SENT_AS_TEXT = ['answer.catalog_linked', 'answer.catalog_trimmed'] as const;

function coded(note: Note): Note {
  if (note.code !== 'text') return note;
  const korean = i18n.getFixedT('ko', 'notes');
  const code = SENT_AS_TEXT.find((one) => korean(one) === note.text);
  return code ? { ...note, code } : note;
}

/** Notes as they are said to a reader, each marked by what it is about. */
export function NoteList({ notes }: { notes: Note[] }) {
  const { t } = useTranslation('notes');
  return (
    <ol className="answer-notes-list">
      {notes.map((note, i) => {
        const family = noteFamily(note);
        const Icon = ICON[family];
        return (
          <li key={i} data-family={family} style={{ ['--i' as string]: i }}>
            <span className="answer-note-mark" aria-hidden="true">
              <Icon size={13} />
            </span>
            <span>
              <WholeDates text={sayNote(t, note)} />
            </span>
          </li>
        );
      })}
    </ol>
  );
}

/** In the window: how the question was read, what to check, how it was counted, the rest folded. */
function NotesWindow({ notes }: { notes: Note[] }) {
  const { t } = useTranslation('project');
  const { t: tn } = useTranslation('notes');
  const heading = useId();
  const reading = notes.filter((note) => note.code === 'text');
  // In each, when it was counted comes first; the rest as the server said it.
  const of = (group: NoteGroup) => {
    const all = notes.filter((note) => note.code !== 'text' && noteGroup(note) === group);
    const timed = (note: Note) => noteFamily(note) === 'time';
    return [...all.filter(timed), ...all.filter((note) => !timed(note))];
  };
  const [check, how, record] = [of('check'), of('how'), of('record')];
  return (
    // Focusable, so the window opens at its first line and scrolls by keyboard.
    <div
      className="answer-notes-body"
      role="region"
      aria-label={t('answer.notesTitle')}
      tabIndex={0}
    >
      {reading.map((note, i) => (
        <p key={i} className="answer-notes-reading">
          <WholeDates text={sayNote(tn, note)} />
        </p>
      ))}
      {check.length > 0 && (
        <section aria-labelledby={`${heading}-check`}>
          <h3 id={`${heading}-check`}>{t('answer.notesCheck')}</h3>
          <NoteList notes={check} />
        </section>
      )}
      {how.length > 0 && (
        <section aria-labelledby={`${heading}-how`}>
          <h3 id={`${heading}-how`}>{t('answer.notesHow')}</h3>
          <NoteList notes={how} />
        </section>
      )}
      {record.length > 0 && (
        <details
          className="answer-notes-record"
          open={record.length === notes.length || undefined}
          onToggle={(event) =>
            event.currentTarget.open && event.currentTarget.scrollIntoView?.({ block: 'nearest' })
          }
        >
          <summary>
            {t('answer.notesRecord', { count: record.length })}
            <ChevronDown size={13} aria-hidden="true" />
          </summary>
          <NoteList notes={record} />
        </details>
      )}
    </div>
  );
}

/**
 * How an answer was read and counted, kept out of the way of the answer: a button that
 * says how many of its notes to check, opening them all in a window of their own (the
 * thread does not grow or scroll for them), each marked by what it is about. The window
 * closes on Escape or its close button, and the focus goes back to the button.
 */
/** `compact`: the icon and count only, as one item of an answer's secondary row. */
export function AnswerNotes({ notes, compact = false }: { notes: Note[]; compact?: boolean }) {
  const { t } = useTranslation('project');
  const [open, setOpen] = useState(false);
  if (!notes.length) return null;
  const all = notes.map(coded);
  const check = all.filter((note) => noteGroup(note) === 'check').length;
  const name = [
    t('answer.notes', { count: notes.length }),
    ...(check ? [t('answer.notesToCheck', { count: check })] : []),
  ].join(', ');
  return (
    <>
      <button
        type="button"
        className="answer-notes-toggle"
        aria-label={name}
        aria-haspopup="dialog"
        title={compact ? name : undefined}
        data-compact={compact || undefined}
        onClick={() => setOpen(true)}
      >
        <Info size={14} aria-hidden="true" />
        {!compact && <span>{t('answer.notesLabel')}</span>}
        {check > 0 && (
          <span className="answer-notes-count" aria-hidden="true">
            {check}
          </span>
        )}
      </button>
      <Dialog
        open={open}
        title={t('answer.notesTitle')}
        onClose={() => setOpen(false)}
        className="answer-notes-dialog"
      >
        <NotesWindow notes={all} />
      </Dialog>
    </>
  );
}
