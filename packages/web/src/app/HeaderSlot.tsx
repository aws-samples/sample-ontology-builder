import { createContext, useContext, type ReactNode } from 'react';
import { createPortal } from 'react-dom';

/** The top bar's place for a page's own controls; the app shell provides it. */
export const HeaderSlotContext = createContext<HTMLElement | null>(null);

/** Renders its children into the top bar, beside the account menu. */
export function HeaderPortal({ children }: { children: ReactNode }) {
  const slot = useContext(HeaderSlotContext);
  return slot ? createPortal(children, slot) : null;
}

/** The middle of the top bar: a page's views (개요 · 지식 · 문서 · 대화). */
export const HeaderCenterContext = createContext<HTMLElement | null>(null);

export function HeaderCenterPortal({ children }: { children: ReactNode }) {
  const slot = useContext(HeaderCenterContext);
  return slot ? createPortal(children, slot) : null;
}
