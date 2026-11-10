import { createContext, useContext, type ReactNode } from 'react';
import { createPortal } from 'react-dom';

/** The shell's place for page controls: top bar or project sidebar. */
export const HeaderSlotContext = createContext<HTMLElement | null>(null);

/** Renders page controls at the shell-provided destination. */
export function HeaderPortal({
  children,
  name,
  ready = true,
}: {
  children: ReactNode;
  name: 'conversation' | 'review';
  ready?: boolean;
}) {
  const slot = useContext(HeaderSlotContext);
  return slot
    ? createPortal(
        <div className="header-control" data-header-control={name} data-ready={ready || undefined}>
          {children}
        </div>,
        slot,
      )
    : null;
}

/** Project navigation carries the shell controls when there is no top bar. */
export const WorkspaceChromeContext = createContext<{
  project: ReactNode;
  controls: ReactNode;
} | null>(null);
