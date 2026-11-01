import type { RelatedRecordsPopulation } from './answer-basis';
import type { Answer } from './questions';

/** Use only the engine's recorded population fact; never infer it from SQL or a table name. */
export function relatedRecordsPopulation(answer: Answer): RelatedRecordsPopulation | undefined {
  const population = answer.read?.population;
  if (!population || population.kind !== 'related_records_only') return undefined;
  const { rows_from: rows, containing_records: containing } = population;
  if (
    !rows ||
    !containing ||
    typeof rows.id !== 'string' ||
    !rows.id.trim() ||
    typeof containing.id !== 'string' ||
    !containing.id.trim() ||
    rows.id === containing.id ||
    typeof rows.label !== 'string' ||
    typeof containing.label !== 'string'
  )
    return undefined;
  return population;
}
