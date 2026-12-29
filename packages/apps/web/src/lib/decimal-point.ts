// A number as the screen writes one, with a share's sign or none. One in a unit of its own
// ("4.1억", "9.8e-05") has no point in common with the numbers around it.
const NUMBER = /^[-−+]?(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.(\d+))?%?$/;

/**
 * What each number of a column lacks after its last digit for the points of all of them to
 * stand under one another ("3.1" beside "3.126": two digits). It is drawn unseen: no digit is
 * added to what was stored. Anything written otherwise stays as it is, and lacks nothing.
 */
export function lacking(texts: (string | null)[]): string[] {
  const places = texts.map((text) => {
    const read = text === null ? null : NUMBER.exec(text);
    return read && (read[1]?.length ?? 0);
  });
  const most = places.reduce<number>((top, some) => Math.max(top, some ?? 0), 0);
  return places.map((some) => {
    if (some === null || some === most) return '';
    return some ? '0'.repeat(most - some) : `.${'0'.repeat(most)}`;
  });
}
