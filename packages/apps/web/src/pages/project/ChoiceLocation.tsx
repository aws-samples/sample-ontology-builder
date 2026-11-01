import type { ReactNode } from 'react';
import { createPortal } from 'react-dom';
import './scope-selection.css';

/** History is read-only; unresolved choices have one current input surface. */
export function ChoiceLocation({
  active,
  host,
  children,
}: {
  active: boolean;
  host?: HTMLElement | null;
  children: ReactNode;
}) {
  if (!active || host === undefined) return children;
  return host ? createPortal(children, host) : null;
}
