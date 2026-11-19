import { lazy, Suspense, useEffect, useState } from 'react';

// Fetched the first time it is opened: no one else downloads it.
const PromptScreen = lazy(() => import('./prompt-screen/PromptScreen'));

/** Ctrl+Shift+S (⌘+Shift+S on a Mac): by the key's place, so any layout or IME opens it. */
export function isPromptShortcut(event: KeyboardEvent): boolean {
  return (
    (event.ctrlKey || event.metaKey) &&
    event.shiftKey &&
    !event.altKey &&
    (event.code === 'KeyS' || event.key.toLowerCase() === 's')
  );
}

/**
 * The prompt screen, opened anywhere in the signed-in app by its shortcut; nothing on the
 * page shows it. Once opened it stays mounted, so what was typed survives closing it.
 */
export function PromptShortcut() {
  const [open, setOpen] = useState(false);
  const [opened, setOpened] = useState(false);
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (!isPromptShortcut(event)) return;
      event.preventDefault();
      setOpen(true);
      setOpened(true);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);
  if (!opened) return null;
  return (
    <Suspense fallback={null}>
      <PromptScreen open={open} onClose={() => setOpen(false)} />
    </Suspense>
  );
}
