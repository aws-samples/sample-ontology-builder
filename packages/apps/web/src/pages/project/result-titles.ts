import i18n, { type Language } from '../../i18n';
import { answerColumns, unsaidNumber, type ColumnFormat } from '../../lib/answer-columns';
import { answerKnowledgeLanguage, answerLanguage } from '../../lib/answer-language';
import { besidePeriod, conditionWords, periodOf } from '../../lib/condition-words';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import type { Answer, Question } from '../../lib/questions';
import { sqlRows, type SqlRows } from '../../lib/sql-outputs';
import { countedPeriod } from './CalculationAvailability';
import { rankedMeasure, rankedMeasures } from './comparison-ranks';
import { questionLabels } from './question-labels';
import { drawnResult } from './report-results';

/** What a result is headed by. `asked`: the question it was calculated for, where the title is
 * a shorter name for it, to be read from there. */
export type ResultTitle = { text: string; asked?: string };

// A question this short names its result itself.
const SHORT = 28;
// A title longer than this is no shorter to read than the question.
const LONGEST = 44;
// More conditions than these are read in the question, not in a title.
const MOST_HELD = 2;
// More rows than this kept by a query are how many it may return, not a "top n" asked for.
const MOST_TOP = 50;

const stands = (format: ColumnFormat) => format.kind === 'measure' || Boolean(format.amount);
/** What an answer was planned by, where a plan is what answered. */
const planOf = ({ engine, spec }: Answer) =>
  (engine ?? 'queryspec') === 'queryspec' ? spec : null;
const joined = (names: string[]) => names.join(i18n.t('agent:report.titles.and'));

/** Whether letters are the first ones of a name's words, in their order ("Rate of return", RR). */
function spells(short: string, name: string): boolean {
  const firsts = name.split(/[\s-]+/u).map((word) => word[0]?.toUpperCase());
  if (firsts[0] !== short[0]) return false;
  let at = 0;
  for (const letter of firsts) if (letter === short[at]) at++;
  return at === short.length;
}

/** A column's name as people write it, or its short form where the question says that one and
 * the name spells it out ("Weighted Score (WS)" and WS): what stands behind "Revenue (USD)" is
 * no name of it. Null for the name of a field. */
function named(label: string, said: string): string | null {
  const name = label.normalize().replace(/\s+/gu, ' ').trim();
  if (!name || /^[a-z0-9_$.]+$/.test(name)) return null;
  const [, long, short] = /^(.+?)\s*[(（]([A-Z][A-Z0-9]{1,7})[)）]$/u.exec(name) ?? [];
  return short && said.includes(short) && spells(short, long) ? short : name;
}

/** The figure whose highest or lowest rows these are, and no others: as its plan says, else as
 * its query cuts them there. */
function topOf(answer: Answer, formats: ColumnFormat[], { limit, order }: SqlRows) {
  const { columns, rows } = answer;
  const plan = planOf(answer);
  if (plan?.top) {
    const { measure = 0, lowest } = plan.top;
    const at = columns.indexOf(plan.measures[measure]?.label);
    return at < 0 || plan.offset ? null : { at, lowest };
  }
  if (!order || limit > MOST_TOP || !formats[order.at] || !stands(formats[order.at])) return null;
  // A place in an order ("Score rank") is read as the figure it belongs to.
  return order.placed ? rankedMeasure(columns, rows, order.at) : order;
}

/** What the result shows, told from its own columns and from which rows its query gives, in
 * what order; null where they do not say it, or not all of it. */
function described(answer: Answer, formats: ColumnFormat[], said: string): string | null {
  const t = i18n.t.bind(i18n);
  const { columns, rows } = answer;
  const given = sqlRows(answer.sql);
  if (!given) return null;
  const names = columns.map((label) => named(label, said));
  const of = (at: number[]) => {
    const found = at.map((i) => names[i]);
    return found.includes(null) ? null : (found as string[]);
  };
  const ranked = rankedMeasures(columns).map((label) => columns.indexOf(label));
  if (ranked.length === 2) {
    const both = of(ranked);
    return both && t('agent:report.titles.ranks', { a: both[0], b: both[1] });
  }
  // The first ones of an order are said to be that, or nothing is said of them.
  const cut = Boolean(planOf(answer)?.top) || rows.length >= given.limit;
  if (cut) {
    const top = topOf(answer, formats, given);
    const by = top && of([top.at]);
    return (
      by &&
      t(top!.lowest ? 'agent:report.titles.lowest' : 'agent:report.titles.top', {
        measure: by[0],
        count: rows.length,
      })
    );
  }
  const every = columns.map((_, i) => i);
  if (given.kept <= MOST_TOP || every.some((i) => unsaidNumber(answer, i, formats[i]))) return null;
  if (rows.length === 1 && formats.every(stands)) {
    const figures = of(every);
    if (!figures) return null;
    // Three names in a row are said again right under them, each over its figure.
    const line = figures.join(' · ');
    return figures.length < 3 && line.length <= SHORT ? line : t('agent:report.titles.figures');
  }
  const groups = every.filter((i) => !stands(formats[i]));
  const measures = every.filter((i) => stands(formats[i]));
  const keys = rows.map((row) => JSON.stringify(groups.map((i) => row[i])));
  if (
    rows.length < 2 ||
    !groups.length ||
    groups.length > 2 ||
    !measures.length ||
    measures.length > 3 ||
    new Set(keys).size !== keys.length
  )
    return null;
  const [by, what] = [of(groups), of(measures)];
  return by && what && t('agent:report.titles.by', { groups: joined(by), measures: joined(what) });
}

/** One thing a result was held to, as its own query says it. `by`: the name of the column, or
 * '' for its days. `text`: the same in a title's words; null where they would not be certain. */
type Held = { by: string; column: string; is: string; text: string | null };

/**
 * What a result was held to: the days asked for, and the values its rows were kept by. A plan
 * says its days itself. Another query says them as conditions, or only by the partitions it
 * reads, which may be a snapshot's newest one or reach past the days asked for.
 */
function heldTo(answer: Answer): Held[] {
  const filters = answer.read?.filters ?? [];
  const plan = planOf(answer);
  const period = plan ? countedPeriod(answer) : periodOf(filters);
  const spans = (period ? [period] : plan ? [] : (answer.read?.periods ?? [])).map(
    ({ start, end }) => (start === end ? start : `${start ?? ''} ~ ${end ?? ''}`),
  );
  const days = [...new Set(spans)].filter((span): span is string => Boolean(span)).join(', ');
  const kept = besidePeriod(filters, period).filter((f) => f.values.length);
  const held = [
    ...(days ? [{ by: '', column: '', is: days, text: period ? days : null }] : []),
    ...kept.map((f) => {
      const is = conditionWords(f.column_label, f.op, f.values);
      return { by: f.column_label, column: f.column, is, text: named(f.column_label, '') && is };
    }),
  ];
  return held.filter((one, i) => held.findIndex(({ is }) => is === one.is) === i);
}

type Draft = {
  id: string;
  asked: string;
  name: string | null;
  held: Held[];
  /** All its plan names; without a plan, what it leaves unsaid is not known. */
  plan?: string;
  /** Its figures, or what may be some, and what they are given for each of. */
  figures: string[];
  groups: string[];
};
const says = ({ held }: Draft, { is }: Held) => held.some((one) => one.is === is);
/** Whether two may give the same figure of the same things: the name of a field says of
 * neither what it is. */
function alike(one: Draft, other: Draft): boolean {
  const unnamed = (names: string[]) => names.some((name) => named(name, '') === null);
  const groups = [one.groups, other.groups];
  return (
    one.groups.length === other.groups.length &&
    (groups.some(unnamed) || one.groups.every((name) => other.groups.includes(name))) &&
    ([one.figures, other.figures].some(unnamed) ||
      one.figures.some((name) => other.figures.includes(name)))
  );
}

/**
 * Whether a result is certainly not held to what another says of a column: it says something
 * else of it, its rows are told apart by it, or its plan never names it. Its silence alone
 * does not say so: each path writes a condition its own way, and its query may not say it.
 */
const without = (one: Draft, held: Held, other: Draft) =>
  !says(one, held) &&
  (one.held.some((h) => h.by === held.by && !says(other, h)) ||
    one.groups.includes(held.by) ||
    Boolean(held.column && one.plan && !one.plan.includes(`"${held.column}"`)));

/**
 * What tells one result from the others in what each says it was held to; null where that is
 * not certain: another says something this one may be held to as well, or both give the same
 * figure of the same things and nothing says for certain why it was calculated twice.
 */
function apart(one: Draft, others: Draft[]): string[] | null {
  const own = one.held.filter((h) => others.some((other) => !says(other, h)));
  const open = others.some((other) =>
    other.held.some((h) => !says(one, h) && !without(one, h, other)),
  );
  const twice = others.some(
    (other) => alike(one, other) && !one.held.some((h) => without(other, h, one)),
  );
  const said = own.map(({ text }) => text);
  return open || twice || said.length > MOST_HELD || said.includes(null)
    ? null
    : (said as string[]);
}

// Two names may begin alike for this long and still be told apart at a glance.
const ALIKE = 12;
// A name shorter than this says too little of what is asked.
const LEAST = 12;
const WORDS = new Intl.Segmenter(undefined, { granularity: 'word' });
const SENTENCE_END = /[.?!](?=\s|$)|[。？！]/gu;

/** What is asked, without what stands in brackets to explain it. */
function unexplained(text: string): string {
  let depth = 0;
  let left = '';
  for (const letter of text) {
    if ('(（'.includes(letter)) depth++;
    else if (depth && ')）'.includes(letter)) depth--;
    else if (!depth) left += letter;
  }
  return depth
    ? text
    : left
        .replace(/ {2,}/gu, ' ')
        .replace(/ (?=[.,?!、。，])/gu, '')
        .trim();
}

/** Where a name may begin: at a word after a space, or in a script that has none after a letter
 * of its own; never between a number and what it counts, nor at what only belongs to the word
 * before it (one letter, a Japanese particle). */
function beginnings(text: string): number[] {
  const words = [...WORDS.segment(text)].filter(({ isWordLike }) => isWordLike);
  return words.flatMap(({ segment, index }, i) => {
    const at = index - /[\p{Ps}\p{Pi}"']*$/u.exec(text.slice(0, index))![0].length;
    const before = text.charAt(at - 1);
    const begins =
      (!before || /[\s\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}、。，]/u.test(before)) &&
      !/^(.|\p{Script=Hiragana}+)$/u.test(segment) &&
      !/\p{N}$/u.test(words[i - 1]?.segment ?? '');
    return begins ? [at] : [];
  });
}

/** Where a part begins to differ from the others: where it leaves them all, or later, where it
 * leaves one that goes on like it for longer than a glance. */
function parting(text: string, others: string[], from: number[]): number {
  const alike = others.map((other) => {
    let length = 0;
    while (length < text.length && text[length] === other[length]) length++;
    return from.findLast((at) => at <= length) ?? 0;
  });
  const most = Math.max(0, ...alike);
  return Math.min(most, ...alike.filter((at) => most - at <= ALIKE));
}

/**
 * What each part of a question is headed by until its result says what it shows: the words of
 * its own question from where they tell it from the others, as far as the sentence goes. The
 * parts repeat what they share (the days, whom they are about), so that the first line of each
 * would read the same.
 */
export function partNames(
  parts: Question[],
  snapshot: KnowledgeSnapshot | undefined,
): Map<string, ResultTitle> {
  const asked = parts.map(({ question }) =>
    questionLabels(question, snapshot).normalize().replace(/\s+/gu, ' ').trim(),
  );
  const texts = asked.map(unexplained);
  const told = texts.map((text) => {
    const from = beginnings(text);
    const parts = parting(
      text,
      texts.filter((other) => other !== text),
      from,
    );
    const ends = [...text.matchAll(SENTENCE_END)].map(({ index }) => index);
    const end = ends.find((at) => at > parts) ?? text.length;
    const sentence = (ends.findLast((at) => at < parts) ?? -1) + 1;
    const enough = from.findLast((at) => at >= sentence && end - at >= LEAST) ?? parts;
    return { shared: text.slice(0, parts), at: Math.min(parts, enough), end };
  });
  const names = texts.map((text, i) => {
    if (asked[i].length <= LONGEST) return asked[i];
    const { shared, end } = told[i];
    // Those that part at one word begin at one word.
    const at = Math.min(...told.flatMap((one) => (one.shared === shared ? one.at : [])));
    const name = text.slice(at, /[.。]/u.test(text.charAt(end)) ? end : end + 1);
    return at ? name.charAt(0).toUpperCase() + name.slice(1) : name;
  });
  return new Map(
    parts.map(({ id }, i) => {
      const alone = names.indexOf(names[i]) === names.lastIndexOf(names[i]);
      const text = (alone && names[i]) || asked[i];
      const whole = text === asked[i] && text.length <= LONGEST;
      return [id, whole ? { text } : { text, asked: asked[i] }];
    }),
  );
}

/**
 * A short title for each result of one answer. The parts of a question repeat what they share,
 * so a long one is headed by what its result shows, from the names in the result itself, and
 * by what tells it from the others: other days, another value of the same column. Where that
 * is not certain it keeps its question: a title never says less than the reader needs to know
 * which is which.
 */
export function resultTitles(
  results: Question[],
  said: string,
  snapshot: KnowledgeSnapshot | undefined,
  language: Language,
): Map<string, ResultTitle> {
  const known = answerKnowledgeLanguage(snapshot, language);
  const drafts = results.flatMap((question): Draft[] => {
    if (!drawnResult(question)) return [];
    const answer = answerLanguage(question.answer!, snapshot, language);
    const formats = answerColumns(answer, known);
    const asked = questionLabels(question.question, snapshot);
    const names = (figures: boolean) =>
      answer.columns.filter(
        (_, i) => (stands(formats[i]) || unsaidNumber(answer, i, formats[i])) === figures,
      );
    return [
      {
        id: question.id,
        asked,
        name:
          asked.length > SHORT && !question.projection_scope
            ? described(answer, formats, `${said}\n${question.question}`)
            : null,
        held: heldTo(answer),
        plan: planOf(answer) ? JSON.stringify({ ...answer.spec, reason: '' }) : undefined,
        figures: names(true),
        groups: names(false),
      },
    ];
  });
  const titles = new Map(
    drafts.flatMap((draft): [string, string][] => {
      const own =
        draft.name === null
          ? null
          : apart(
              draft,
              drafts.filter((other) => other !== draft),
            );
      const text = own && [draft.name, ...own].join(' · ');
      return text && text.length <= LONGEST ? [[draft.id, text]] : [];
    }),
  );
  const twice = (text: string) => [...titles.values()].filter((one) => one === text).length > 1;
  return new Map(
    results.map(({ id, question }) => {
      const asked = questionLabels(question, snapshot);
      const text = titles.get(id);
      return [id, text && text !== asked && !twice(text) ? { text, asked } : { text: asked }];
    }),
  );
}
