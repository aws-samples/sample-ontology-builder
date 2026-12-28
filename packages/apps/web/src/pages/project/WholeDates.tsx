// A day or a month as it is written in full: 2026-08-29, 2026-08.
const DATE = /\b((?:19|20)\d{2}-(?:0[1-9]|1[0-2])(?:-(?:0[1-9]|[12]\d|3[01]))?)(?!\d)/;

/**
 * Words with each of their dates on one line. A browser may break a line after a hyphen, and a
 * date in two pieces reads as two numbers. The words themselves stay as they were written.
 */
export function WholeDates({ text }: { text: string }) {
  const parts = text.split(DATE);
  if (parts.length === 1) return text;
  return parts.map((part, i) =>
    i % 2 ? (
      <span key={i} style={{ whiteSpace: 'nowrap' }}>
        {part}
      </span>
    ) : (
      part
    ),
  );
}
