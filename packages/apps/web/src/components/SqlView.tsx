import { useEffect, useState } from 'react';
import './sql-view.css';

// The SQL formatter and highlighter are large and only some screens show SQL: each comes
// on its own the first time it is needed, once.
let formatter: Promise<typeof import('sql-formatter')> | null = null;
let highlighter: Promise<(code: string) => string> | null = null;

const loadFormatter = () => (formatter ??= import('sql-formatter'));
const loadHighlighter = () =>
  (highlighter ??= Promise.all([
    import('highlight.js/lib/core'),
    import('highlight.js/lib/languages/sql'),
  ]).then(([{ default: hljs }, { default: sql }]) => {
    hljs.registerLanguage('sql', sql);
    return (code: string) => hljs.highlight(code, { language: 'sql' }).value;
  }));

/** SQL laid out a clause to a line (Athena speaks Trino); as written when it cannot be. */
export async function formatSql(text: string): Promise<string> {
  const { format } = await loadFormatter();
  try {
    return format(text, { language: 'trino', keywordCase: 'upper', tabWidth: 2 });
  } catch {
    return text;
  }
}

/** SQL laid out (formatSql): as written until the formatter has come. */
export function useFormattedSql(text: string): string {
  const [laid, setLaid] = useState<{ from: string; to: string } | null>(null);
  useEffect(() => {
    let current = true;
    void formatSql(text).then((to) => current && setLaid({ from: text, to }));
    return () => {
      current = false;
    };
  }, [text]);
  return laid?.from === text ? laid.to : text;
}

/**
 * SQL to read: laid out by clause and coloured by what each word is, each once its code
 * has come (plain before). highlight.js escapes the text it marks, so its markup is safe
 * to set.
 */
export function SqlView({ sql: text }: { sql: string }) {
  const laid = useFormattedSql(text);
  const [marked, setMarked] = useState<{ from: string; html: string } | null>(null);
  useEffect(() => {
    let current = true;
    void loadHighlighter().then(
      (highlight) => current && setMarked({ from: laid, html: highlight(laid) }),
    );
    return () => {
      current = false;
    };
  }, [laid]);
  return (
    <pre className="sql-view">
      {marked?.from === laid ? (
        <code dangerouslySetInnerHTML={{ __html: marked.html }} />
      ) : (
        <code>{laid}</code>
      )}
    </pre>
  );
}
