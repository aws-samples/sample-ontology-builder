import { engineNumber, type ColumnFormat } from '../../lib/answer-columns';
import { returnedRole } from '../../lib/answer-values';
import type { Answer } from '../../lib/questions';

/** Align only plain, typed measures in this table. Use the engine's decimal
 * strings, never the type's scale or a conversion to a binary number. */
export function tableFormats(answer: Answer, formats: ColumnFormat[]): ColumnFormat[] {
  const { columns, column_types: types, rows, spec } = answer;
  if (!spec || answer.engine !== 'queryspec' || types?.length !== columns.length || rows.length < 2)
    return formats;
  return formats.map((format, i) => {
    const label = columns[i];
    if (
      format.decimals != null ||
      format.kind !== 'measure' ||
      !format.numeric ||
      format.reading !== 'number' ||
      !engineNumber(types[i]) ||
      returnedRole(answer, i) !== 'measure' ||
      columns.indexOf(label) !== columns.lastIndexOf(label) ||
      spec.dimensions.some((d) => d.label === label) ||
      answer.read?.ratios?.some((ratio) => ratio.position == null || ratio.position === i) ||
      /%\s*[)\]]?\s*$/u.test(label.normalize('NFKC'))
    )
      return format;
    const named = spec.measures.filter((m) => m.label === label);
    if (named.length !== 1 || named[0].decimals != null || named[0].divide_by || named[0].derive)
      return format;

    let places = 0;
    for (const row of rows) {
      const value = row[i];
      if (value === null) continue;
      const decimal = /^-?(?:0|[1-9]\d*)(?:\.(\d{1,6}))?$/.exec(value);
      if (!decimal) return format;
      places = Math.max(places, decimal[1]?.length ?? 0);
    }
    return places ? { ...format, decimals: places } : format;
  });
}

/** Rows a report shows in full; more than these scroll inside their own frame. */
export const REPORT_ROWS = 24;

/** The answer with these of its columns, in this order; the rows stay as they were counted. */
export function withColumns(answer: Answer, at: number[]): Answer {
  return {
    ...answer,
    columns: at.map((i) => answer.columns[i]),
    column_types: answer.column_types && at.map((i) => answer.column_types![i]),
    rows: answer.rows.map((row) => at.map((i) => row[i])),
  };
}
