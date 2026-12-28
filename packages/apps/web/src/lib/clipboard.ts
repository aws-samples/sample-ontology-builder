import type { Copied } from './copied-answer';

/**
 * Puts both forms of a text on the clipboard; rejects when nothing was written.
 *
 * The write is asked for in the same turn as the press, with what it writes still on its
 * way: Safari refuses one asked for after an await, and Firefox one a few seconds later.
 * A browser that has no ClipboardItem, or refuses the pair, gets the plain text.
 */
export async function copyBoth(content: Promise<Copied>): Promise<void> {
  const clipboard = navigator.clipboard as Clipboard | undefined;
  if (clipboard?.write && typeof ClipboardItem !== 'undefined') {
    const form = (type: string, of: keyof Copied) => {
      const blob = content.then((made) => new Blob([made[of]], { type }));
      // Content that could not be made is told once, by the text below.
      blob.catch(() => {});
      return blob;
    };
    try {
      await clipboard.write([
        new ClipboardItem({
          'text/html': form('text/html', 'html'),
          'text/plain': form('text/plain', 'text'),
        }),
      ]);
      return;
    } catch {
      // The plain text below; its own refusal is the caller's to say.
    }
  }
  const { text } = await content;
  if (!clipboard) throw new Error('no clipboard');
  await clipboard.writeText(text);
}
