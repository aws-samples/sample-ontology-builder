import limit from '../../../../core/query/question_limit.json';

/**
 * The most characters a question may have, and one's own words answering a question asked
 * back: the API's limit (core/query/question_limit.json, which question_intake reads), so
 * the screen never sends what the API refuses nor stops what it takes.
 */
export const QUESTION_CHARACTERS: number = limit.characters;

/** Its length as the API counts it: characters (code points), the surrounding spaces
 * stripped, so a character outside the basic plane counts once. */
export const questionLength = (text: string) => [...text.trim()].length;

/** Within the limit: what may be sent. Over it, nothing is cut; it waits to be shortened. */
export const withinQuestionLimit = (text: string) => questionLength(text) <= QUESTION_CHARACTERS;
