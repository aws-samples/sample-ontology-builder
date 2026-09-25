import hljs from 'highlight.js/lib/core';
import sql from 'highlight.js/lib/languages/sql';
import { useMemo } from 'react';
import { format } from 'sql-formatter';
import './sql-view.css';

hljs.registerLanguage('sql', sql);

/** SQL laid out a clause to a line (Athena speaks Trino); as written when it cannot be. */
export function formatSql(text: string): string {
  try {
    return format(text, { language: 'trino', keywordCase: 'upper', tabWidth: 2 });
  } catch {
    return text;
  }
}

/**
 * SQL to read: laid out by clause and coloured by what each word is. highlight.js
 * escapes the text it marks, so its markup is safe to set.
 */
export function SqlView({ sql: text }: { sql: string }) {
  const html = useMemo(() => hljs.highlight(formatSql(text), { language: 'sql' }).value, [text]);
  return (
    <pre className="sql-view">
      <code dangerouslySetInnerHTML={{ __html: html }} />
    </pre>
  );
}
