import { X } from 'lucide-react';
import { useLayoutEffect, useRef, type CSSProperties, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import './ui.css';

/** Native modal dialog: focus trapping, Escape and backdrop come from the platform. */
export function Dialog({
  open,
  id,
  title,
  onClose,
  children,
  wide = false,
  className,
  style,
}: {
  open: boolean;
  id?: string;
  title: string;
  onClose: () => void;
  children: ReactNode;
  wide?: boolean;
  className?: string;
  style?: CSSProperties;
}) {
  const { t } = useTranslation();
  const ref = useRef<HTMLDialogElement>(null);
  const leaving = useRef(false);

  useLayoutEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    if (open && !dialog.open) dialog.showModal();
    if (!open && dialog.open) dialog.close();
  }, [open]);
  // A dialog drawn only while it is open is closed by taking it out of the page, and a
  // modal removed open gives the focus to <body>. Closed first, before React removes it,
  // the platform gives the focus back to what had it when it opened, as an `open` of
  // false does (a window that opens the next one and closes itself leaves that one's
  // closing the same place to go back to). A layout effect's cleanup runs while the
  // dialog is still in the page; its `close` event, a task later, is no one's to answer.
  useLayoutEffect(() => {
    const dialog = ref.current;
    leaving.current = false;
    return () => {
      if (!dialog?.open) return;
      leaving.current = true;
      dialog.close();
    };
  }, []);

  return (
    <dialog
      ref={ref}
      id={id}
      className={['dialog', wide && 'dialog-wide', className].filter(Boolean).join(' ')}
      style={style}
      aria-label={title}
      // Escape closes through React too. A native close leaves `open` true until its
      // queued close event, so a quick new selection can otherwise be lost in that gap.
      onCancel={(event) => {
        if (event.target !== event.currentTarget || event.defaultPrevented) return;
        event.preventDefault();
        onClose();
      }}
      // A dialog opened inside this one closes too; React passes that event up the tree.
      // The platform fires `close` a task after the closing, in Chromium at times a frame
      // later: one that finds the dialog open is an old closing's, the dialog opened again
      // since (closed, then the gear's Enter at once), and would close it as it opens.
      onClose={(event) => {
        if (event.target === event.currentTarget && !event.currentTarget.open && !leaving.current)
          onClose();
      }}
    >
      <header className="dialog-header">
        <h2>{title}</h2>
      </header>
      {open && children}
      {/* After the content, so opening gives the focus to the first thing in it (the
          dialog focuses its first focusable); drawn at the top right all the same. */}
      <button type="button" className="dialog-close" aria-label={t('close')} onClick={onClose}>
        <X size={18} aria-hidden="true" />
      </button>
    </dialog>
  );
}
