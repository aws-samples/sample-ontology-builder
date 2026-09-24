import { createContext, useContext, type ReactNode } from 'react';
import { createPortal } from 'react-dom';

/** The top bar's place for a page's own controls; the app shell provides it. */
export const HeaderSlotContext = createContext<HTMLElement | null>(null);

/** Renders its children into the top bar, beside the account menu. */
export function HeaderPortal({ children }: { children: ReactNode }) {
  const slot = useContext(HeaderSlotContext);
  return slot ? createPortal(children, slot) : null;
}
