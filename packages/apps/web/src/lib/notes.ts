import type { TFunction } from 'i18next';

/** How an answer was computed: a code and its values (core/query/notes.py). */
export type Note = {
  code: string;
  params: Record<string, string | number | Note>;
  /** The note in Korean, for a code this screen does not know. */
  text: string;
};

/** The note in the reader's language: its phrases first, then the note around them. */
export function sayNote(t: TFunction<'notes'>, note: Note): string {
  const values = Object.fromEntries(
    Object.entries(note.params).map(([key, value]) => [
      key,
      typeof value === 'object' ? sayNote(t, value) : value,
    ]),
  );
  return t(note.code as never, {
    ...values,
    defaultValue: note.text,
    interpolation: { escapeValue: false },
  }) as string;
}

/** A stored diagnostic can repeat a structured note; only that exact message is localized. */
export function sayNoteText(t: TFunction<'notes'>, text: string, notes: Note[]): string {
  const note = notes.find((candidate) => candidate.text === text);
  return note ? sayNote(t, note) : text;
}
