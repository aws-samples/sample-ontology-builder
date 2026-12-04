import type ko from '../ko/refusals';
import refusals from '../../../../../../core/query/refusal_texts/en.json';

/** Query refusal codes and parameters (core/query/refusal_texts, ko/refusals.ts). */
export default refusals satisfies Record<keyof typeof ko, string>;
