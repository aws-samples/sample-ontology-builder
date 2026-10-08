import { useRef, type ReactNode } from 'react';

/**
 * A row of tabs as the ARIA pattern has it: one Tab stop (the tab selected), the arrows
 * move and select, Home and End go to the ends, and each tab names the panel it shows.
 * `panelId(key)` is the id the panel carries (role="tabpanel", aria-labelledby=tabId).
 */
export function TabList<K extends string>({
  label,
  tabs,
  value,
  onChange,
  idBase,
  className,
  render,
}: {
  label: string;
  tabs: readonly K[];
  value: K;
  onChange: (key: K) => void;
  idBase: string;
  className?: string;
  render: (key: K) => ReactNode;
}) {
  const buttons = useRef<(HTMLButtonElement | null)[]>([]);
  const go = (index: number) => {
    const at = (index + tabs.length) % tabs.length;
    onChange(tabs[at]);
    buttons.current[at]?.focus();
  };
  return (
    <div
      className={className}
      role="tablist"
      aria-label={label}
      onKeyDown={(event) => {
        const now = tabs.indexOf(value);
        const moves: Record<string, number> = {
          ArrowRight: now + 1,
          ArrowLeft: now - 1,
          Home: 0,
          End: tabs.length - 1,
        };
        if (event.key in moves) {
          event.preventDefault();
          go(moves[event.key]);
        }
      }}
    >
      {tabs.map((key, i) => (
        <button
          key={key}
          ref={(el) => {
            buttons.current[i] = el;
          }}
          id={tabId(idBase, key)}
          type="button"
          role="tab"
          aria-selected={key === value}
          aria-controls={panelId(idBase, key)}
          tabIndex={key === value ? 0 : -1}
          onClick={() => onChange(key)}
        >
          {render(key)}
        </button>
      ))}
    </div>
  );
}

export const tabId = (base: string, key: string) => `${base}-tab-${key}`;
export const panelId = (base: string, key: string) => `${base}-panel-${key}`;
