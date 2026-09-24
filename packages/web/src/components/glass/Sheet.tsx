import { ChevronRight, X } from 'lucide-react';
import { useEffect, useRef, type ReactNode } from 'react';
import './glass-layers.css';

export type Crumb = { label: string; onOpen?: () => void };

/**
 * The third layer: one thing on its own, over the overview (still there, blurred).
 * The path above says where it is and leads back.
 */
export function Sheet({
  crumbs,
  onClose,
  actions,
  children,
}: {
  crumbs: Crumb[];
  onClose: () => void;
  actions?: ReactNode;
  children: ReactNode;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current;
    if (dialog && !dialog.open) dialog.showModal();
  }, []);
  const title = crumbs.at(-1)?.label ?? '';
  return (
    <dialog
      ref={ref}
      className="glass glass-sheet"
      aria-label={title}
      onClose={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <header className="sheet-head">
        <nav aria-label="위치" className="sheet-crumbs">
          <button type="button" onClick={onClose}>
            개요
          </button>
          {crumbs.map((crumb, index) => (
            <span key={`${crumb.label}-${index}`}>
              <ChevronRight size={14} aria-hidden="true" />
              {crumb.onOpen && index < crumbs.length - 1 ? (
                <button type="button" onClick={crumb.onOpen}>
                  {crumb.label}
                </button>
              ) : (
                <strong>{crumb.label}</strong>
              )}
            </span>
          ))}
        </nav>
        <div className="sheet-actions">
          {actions}
          <button type="button" className="glass-icon" aria-label="닫기" onClick={onClose}>
            <X size={17} aria-hidden="true" />
          </button>
        </div>
      </header>
      <div className="sheet-body">{children}</div>
    </dialog>
  );
}
