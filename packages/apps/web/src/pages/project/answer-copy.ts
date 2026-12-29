import i18n, { locale } from '../../i18n';
import { answerColumns } from '../../lib/answer-columns';
import { answerKnowledgeLanguage, answerLanguage } from '../../lib/answer-language';
import { outcomeOfAnswer } from '../../lib/answer-quality';
import { copiedCell, copiedTable, el, type CopyNode } from '../../lib/copied-answer';
import { fullNumber } from '../../lib/format';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import { noteGroup } from './note-group';
import { sayNote } from '../../lib/notes';
import type { Answer, Question } from '../../lib/questions';
import type { Exchange } from './agent-thread';
import { assumedNotes, leftOutNotes } from './AnswerAssumptions';
import { answerProblem } from './answer-problem';
import { populationText } from './AnswerPopulation';
import { availabilityNotes } from './CalculationAvailability';
import { completedCalculationPlans } from './CurrentCalculation';
import {
  documentAnswerPassages,
  documentReferences,
  sectionDocuments,
} from './document-references';
import { hostReply, repeatedNotice } from './host-reply';
import { resultForm } from './result-form';
import { resultTitle } from './result-summary';

/** One answer as it stands in the thread: the replies it is told in, and its results. */
export type AnswerParts = {
  exchanges: Exchange[];
  results: Question[];
  snapshot?: KnowledgeSnapshot;
};

const text = () => i18n.getFixedT(null, 'project');
const line = (label: string, value: string) => text()('answer.copy.line', { label, value });
const paragraph = (lines: CopyNode[]) =>
  el(
    'p',
    lines.flatMap((said, index) => (index ? [el('br', []), said] : [said])),
  );

/** Whether a question, or the turn it was asked in, is one its reader may no longer read. */
const closed = ({ question, turn }: Pick<Exchange, 'question' | 'turn'>) =>
  Boolean(
    question.withheld ||
    question.cancel_requested ||
    turn?.withheld ||
    turn?.cancel_requested ||
    ['failed', 'cancelled'].includes(turn?.status ?? ''),
  );

/** A reply that only asks its reader to choose is no answer yet. */
const asking = ({ results }: Exchange) =>
  results.some(({ status }) => ['needs_clarification', 'clarified'].includes(status)) &&
  !results.some(({ status }) => status === 'answered');

const said = (exchange: Exchange) =>
  exchange.question.status === 'chat' && !closed(exchange) && !asking(exchange);

const answered = (question: Question) =>
  ['answered', 'not_answerable'].includes(question.status) &&
  Boolean(question.answer) &&
  !question.withheld &&
  !question.cancel_requested;

/** Whether there is an answer to copy: words, or a result, that its reader sees. */
export const hasAnswer = ({ exchanges, results }: AnswerParts): boolean =>
  results.some(answered) ||
  exchanges.some(
    (exchange) =>
      said(exchange) &&
      Boolean(
        exchange.question.answer?.message.trim() || exchange.turn?.published_sections?.length,
      ),
  );

/** The final words of one reply, and the documents they were drawn from. */
function reply(
  exchange: Exchange,
  worded: (question: Question) => Question,
  read: (markdown: string) => CopyNode[],
): CopyNode[] {
  const { question, turn, results } = exchange;
  const notice = hostReply(question, turn, repeatedNotice(question, turn, results));
  const message = notice ?? worded(question).answer?.message ?? '';
  // The published sections are the reply, but where its words are a translation (AnswerCard).
  const sections =
    message === (question.answer?.message ?? '') &&
    (!question.response_language || question.response_language === locale())
      ? (turn?.published_sections ?? [])
      : [];
  const documents = documentReferences(
    documentAnswerPassages(question, turn),
    text()('documentAnswer.unnamed'),
  );
  const body = sections.length
    ? sections.flatMap((section) => {
        const nodes = read(section.text);
        const cited = sectionDocuments(section, documents).map(({ number }) => `[${number}]`);
        const last = nodes.at(-1);
        if (!cited.length) return nodes;
        const marks = ` ${cited.join('')}`;
        return last && typeof last !== 'string' && last.tag === 'p'
          ? [...nodes.slice(0, -1), { ...last, children: [...last.children, marks] }]
          : [...nodes, el('p', [marks])];
      })
    : // Only a turn's words are markdown; a plain reply is shown as it was written.
      turn || question.parts?.length
      ? read(message)
      : [el('p', [message])];
  return documents.length
    ? [
        ...body,
        el('p', [
          text()('answer.copy.sources', {
            documents: documents
              .map(({ number, name }) => (sections.length ? `[${number}] ${name}` : name))
              .join(' · '),
          }),
        ]),
      ]
    : body;
}

/** How many of its rows a cut table holds, for a reader who cannot open the rest. */
function cut(answer: Answer): string | undefined {
  const note = (code: string) => answer.notes.find((item) => item.code === code);
  const shown = fullNumber(answer.rows.length);
  const counted = note('answer.rows_counted');
  if (counted) return text()('answer.copy.counted', { shown, total: String(counted.params.total) });
  if (note('answer.truncated_newest')) return text()('answer.copy.newest', { shown });
  return note('answer.truncated') || note('answer.rows_uncounted')
    ? text()('answer.copy.first', { shown })
    : undefined;
}

/** What must be known to read its figures: what the card says beside them, and the period. */
function basisOf(question: Question, answer: Answer, snapshot?: KnowledgeSnapshot): string[] {
  const period = completedCalculationPlans([question], snapshot)[0]?.period;
  const notes = [
    ...availabilityNotes(answer),
    ...assumedNotes(answer),
    ...leftOutNotes(answer),
    // The short row-count line in cut() already covers truncation.
    ...answer.notes.filter(
      (note) =>
        noteGroup(note) === 'check' &&
        ![
          'answer.truncated',
          'answer.truncated_newest',
          'answer.rows_counted',
          'answer.rows_uncounted',
        ].includes(note.code),
    ),
  ];
  return [
    outcomeOfAnswer(answer) === 'unconfirmed' && answer.rows.length
      ? text()('answer.unconfirmed')
      : '',
    period ? line(i18n.t('agent:calculation.period'), period) : '',
    ...new Set(notes.map((note) => sayNote(i18n.getFixedT(null, 'notes'), note))),
    populationText(text(), answer, snapshot) ?? '',
  ].filter(Boolean);
}

type Part = {
  title: string;
  /** A lone figure: its label and value, on one line. */
  figure?: { label: string; value: string };
  nodes: CopyNode[];
  basis: string[];
};

function part(
  recorded: Question,
  worded: (question: Question) => Question,
  told: boolean,
  original?: KnowledgeSnapshot,
): Part | undefined {
  if (!answered(recorded)) return undefined;
  const snapshot = answerKnowledgeLanguage(original);
  const question = worded(recorded);
  const answer = answerLanguage(question.answer!, original);
  const title = resultTitle({ ...question, answer }, snapshot);
  if (question.status === 'not_answerable')
    // The reply above it says why, in fuller words.
    return told
      ? undefined
      : {
          title,
          nodes: [el('p', [answerProblem({ ...question, answer })])],
          basis: [populationText(text(), answer, snapshot, false) ?? ''].filter(Boolean),
        };
  const formats = answerColumns(answer, snapshot);
  const form = resultForm(answer, formats);
  const value = (index: number) => copiedCell(answer.rows[0][index], formats[index]);
  const nodes: CopyNode[] = [];
  let figure: Part['figure'];
  if (form === 'unconfirmed') nodes.push(el('p', [text()('answer.unconfirmedEmpty')]));
  if (form === 'empty') nodes.push(el('p', [text()('answer.empty')]));
  if (form === 'figure') figure = { label: answer.columns[0], value: value(0) };
  if (form === 'figures' || form === 'rows') {
    const table = copiedTable(answer, formats);
    // A row of figures is a line each in a message, and cells in a spreadsheet.
    if (form === 'figures')
      table.text = [paragraph(answer.columns.map((label, index) => line(label, value(index))))];
    nodes.push(table);
  }
  const rows = cut(answer);
  if (rows) nodes.push(el('p', [rows]));
  // Without a reply around it the card says itself how the question was read.
  if (!told && answer.reason_shown) nodes.push(el('p', [answer.reason_shown]));
  return { title, figure, nodes, basis: basisOf(question, answer, original) };
}

/**
 * An answer as a tree for the clipboard, in the order it is best read elsewhere: what was
 * found, in the reply's words (a messenger previews its first line, and a long table does not
 * bury it); each result, under its name when there are several; then what all of it was
 * counted under, once. `worded` gives a question in the words its card shows it in, `read`
 * a reply's markdown as a tree.
 */
export function answerTree(
  { exchanges, results, snapshot }: AnswerParts,
  worded: (question: Question) => Question,
  read: (markdown: string) => CopyNode[],
): CopyNode[] {
  const replies = exchanges
    .filter((exchange) => said(exchange))
    .flatMap((exchange) => reply(exchange, worded, read));
  const parts = results.flatMap(
    (result) => part(result, worded, replies.length > 0, snapshot) ?? [],
  );
  const conditions = [...exchanges.map(({ question }) => question), ...results].flatMap(
    ({ applied_answer: given, withheld, cancel_requested: stopped }) =>
      given && !withheld && !stopped ? [line(given.term, given.meaning)] : [],
  );
  const common =
    parts.length > 1
      ? parts[0].basis.filter((item) => parts.every(({ basis }) => basis.includes(item)))
      : [];
  const labels = parts.map(({ figure }) => figure?.label);
  const nodes: CopyNode[] = [];
  let figures: string[] = [];
  const close = () => {
    if (figures.length) nodes.push(paragraph(figures));
    figures = [];
  };
  for (const { title, figure, nodes: own, basis } of parts) {
    const rest = basis.filter((item) => !common.includes(item));
    // A figure's own label names it, unless another figure has the same one.
    const named =
      parts.length > 1 &&
      !(figure && labels.filter((label) => label === figure.label).length === 1);
    if (named || rest.length || own.length) close();
    if (named) nodes.push(el('p', [el('strong', [title])]));
    if (figure) figures.push(line(figure.label, figure.value));
    if (named || rest.length || own.length) close();
    nodes.push(...own);
    if (rest.length) nodes.push(paragraph(rest));
  }
  close();
  const shared = [...new Set([...common, ...conditions])];
  return [...replies, ...nodes, ...(shared.length ? [paragraph(shared)] : [])];
}
