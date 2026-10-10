import { ChevronDown } from 'lucide-react';
import type { ComponentProps } from 'react';
import './combo.css';

/** Native selection with the shared glass control appearance. */
export function Select({ className = '', ...props }: ComponentProps<'select'>) {
  return (
    <span className={`select-control ${className}`}>
      <select {...props} className="combo-control" />
      <ChevronDown size={14} aria-hidden="true" />
    </span>
  );
}
