import { FileText } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Dialog } from '../../components/Dialog';
import { pickText, textForms } from '../../lib/display-text';
import {
  KNOWLEDGE_LANGUAGES,
  type KnowledgeLanguage,
  type KnowledgeSnapshot,
} from '../../lib/knowledge';
import type { DocumentEvidence, Question } from '../../lib/questions';
import { DocumentQuote } from './DocumentQuote';
import { questionLabels } from './question-labels';

/** Text reduced to its letters and digits, for telling two sayings of one thing apart. */
const bare = (text: string) => text.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, '');

/** The script most of a text's letters are in: what its reader must read. */
export function scriptOf(text: string): 'hangul' | 'kana' | 'latin' | 'other' {
  const count = (re: RegExp) => (text.match(re) ?? []).length;
  const found = [
    ['hangul', count(/[\uac00-\ud7a3]/g)],
    ['kana', count(/[\u3040-\u30ff]/g)],
    ['latin', count(/[A-Za-z]/g)],
  ] as const;
  const [script, n] = [...found].sort((a, b) => b[1] - a[1])[0];
  return n ? script : 'other';
}

/** Whether two sayings are one, but for a word ending ("기준으로 나눈다", "로 나눈다"):
 *  nine in ten of their letter pairs shared. */
function oneSaying(a: string, b: string): boolean {
  const [x, y] = [bare(a), bare(b)];
  if (x === y) return true;
  const pairs = (text: string) => {
    const seen = new Map<string, number>();
    for (let i = 0; i < text.length - 1; i++)
      seen.set(text.slice(i, i + 2), (seen.get(text.slice(i, i + 2)) ?? 0) + 1);
    return seen;
  };
  const [px, py] = [pairs(x), pairs(y)];
  let shared = 0;
  for (const [pair, n] of px) shared += Math.min(n, py.get(pair) ?? 0);
  return (2 * shared) / Math.max(1, x.length + y.length - 2) >= 0.9;
}

type Saying = { text: string; language?: KnowledgeLanguage };
type Passage = {
  key: string;
  document: string;
  segment: number;
  quote: string;
  /** Each word or instance the passage is about, with what it is (definition, metric...). */
  terms: { about: string; kinds: DocumentEvidence['kind'][] }[];
  /** The analysis' sayings of it, but one that is the quote's own words. */
  sayings: Saying[];
};

/** The analysis' text of an evidence in the reader's language, and that language. */
function saying(item: DocumentEvidence): Saying {
  // Evidence.text is an analysis explanation, not the verbatim source quote. Its words
  // prepared with the analysis in the reader's language come first (kept, not asked:
  // display-text.pickText); else its own, whose language only an unambiguous script tells
  // (Latin text and Han characters alone do not).
  const kept = pickText({ description: item.text, forms: textForms(item.texts) });
  const language =
    kept.state === 'ready' && KNOWLEDGE_LANGUAGES.includes(kept.language as KnowledgeLanguage)
      ? (kept.language as KnowledgeLanguage)
      : /[\uac00-\ud7a3]/.test(item.text)
        ? 'ko'
        : /[\u3040-\u30ff]/.test(item.text)
          ? 'ja'
          : undefined;
  return { text: kept.description, language };
}

// Only ordinary prose. Keep whitespace in literals, technical notation,
// code and multi-line quotations. Always display a verbatim source.
function passageText(text: string) {
  const source = text.trim();
  return /^[\p{L}\p{M} ,]+[.。]?$/u.test(source)
    ? source.replace(/ +/g, ' ').replace(/[.。]$/u, '')
    : source;
}

// An operator or decimal point can distinguish two rules in one segment.
// With no direct quotation, keep distinct explanations apart.
function passageKey(item: DocumentEvidence) {
  return JSON.stringify([
    item.document_id,
    item.document,
    item.segment,
    passageText(item.quote) || [item.about, item.kind, item.text, item.texts],
  ]);
}

type Source = { id: string; label: string; evidence: DocumentEvidence[] };
/** What each result is headed by where they stand together: its number and its title. */
type Headings = ReadonlyMap<string, { place: string; text?: string }>;

/** Only combine citations from readable calculations of this exchange and version.
 * The individual result cards remain available if provenance is incomplete. */
export function sharedDocuments(
  results: Question[],
  snapshot?: KnowledgeSnapshot,
  headings?: Headings,
): Source[] | null {
  const [first] = results;
  if (!first || new Set(results.map((q) => q.id)).size !== results.length) return null;
  const sources: Source[] = [];
  for (const q of results) {
    if (
      q.status !== 'answered' ||
      q.withheld ||
      q.cancel_requested ||
      q.answer?.status !== 'answered' ||
      q.project_id !== first.project_id ||
      q.conversation_id !== first.conversation_id ||
      q.agent_turn_id !== first.agent_turn_id ||
      q.projection_scope ||
      q.answer.knowledge_version !== first.answer?.knowledge_version
    )
      return null;
    const evidence = q.answer.evidence ?? [];
    if (!evidence.length) continue;
    if (evidence.some((e) => !e.document_id || !Number.isInteger(e.segment) || e.segment < 0))
      return null;
    const { place, text } = headings?.get(q.id) ?? {};
    sources.push({
      id: q.id,
      label: `${place ?? sources.length + 1}. ${text ?? questionLabels(q.question, snapshot)}`,
      evidence,
    });
  }
  return sources.length > 1 ? sources : null;
}

/** One passage of a document once, however many of the answer's words it speaks to. */
function passages(evidence: DocumentEvidence[], exact: boolean): Passage[] {
  const found = new Map<string, Passage>();
  for (const item of evidence) {
    const key = passageKey(item);
    const passage = found.get(key) ?? {
      key,
      document: item.document,
      segment: item.segment,
      quote: item.quote.trim(),
      terms: [],
      sayings: [],
    };
    found.set(key, passage);
    const about = item.about.trim();
    const term = passage.terms.find((t) => t.about === about);
    if (term) {
      if (!term.kinds.includes(item.kind)) term.kinds.push(item.kind);
    } else passage.terms.push({ about, kinds: [item.kind] });
    const said = item.text ? saying(item) : undefined;
    if (
      said?.text &&
      (exact
        ? passageText(said.text) !== passageText(passage.quote)
        : bare(said.text) !== bare(passage.quote)) &&
      !passage.sayings.some((s) => (exact ? s.text === said.text : oneSaying(s.text, said.text)))
    )
      passage.sayings.push(said);
  }
  return [...found.values()];
}

/**
 * What the project's documents say about the answer's words and instances: each passage
 * once, as a card. The words it speaks to (and what they are, as tags) head it, its own
 * words are quoted, the document and the piece it is from stand under; the analysis'
 * explanation is folded beneath (shown where the quote is in another script), and left
 * out where it is the quote's own words.
 */
type Evidence = { evidence: DocumentEvidence[] } | { sources: Source[] };

export function DocumentsSay(props: Evidence) {
  const { t } = useTranslation('project');
  // Opened, it stays on the results it was opened with: those that come in meanwhile are read
  // the next time, and one that may no longer be read goes at once.
  const [held, setHeld] = useState<ReadonlySet<string> | null>(null);
  const sources =
    'sources' in props ? props.sources : [{ id: '', label: '', evidence: props.evidence }];
  const read = held ? sources.filter(({ id }) => held.has(id)) : sources;
  if (held && !read.some((source) => source.evidence.length)) setHeld(null);
  const count = new Set(sources.flatMap((source) => source.evidence).map(passageKey)).size;
  if (!count) return null;
  const label = t('answer.documentsSay');
  return (
    <>
      <button
        type="button"
        className="answer-documents-toggle"
        aria-haspopup="dialog"
        onClick={() => setHeld(new Set(sources.map(({ id }) => id)))}
      >
        <FileText size={14} aria-hidden="true" />
        <span>{label}</span> <span className="answer-notes-count">{count}</span>
      </button>
      <Dialog
        open={held !== null}
        title={label}
        onClose={() => setHeld(null)}
        className="answer-documents-dialog"
      >
        <DocumentPassages
          evidence={read.flatMap((source) => source.evidence)}
          sources={read.length > 1 ? read : undefined}
        />
      </Dialog>
    </>
  );
}

function DocumentPassages({
  evidence,
  sources,
}: {
  evidence: DocumentEvidence[];
  sources?: Source[];
}) {
  const { t: agent } = useTranslation('agent');
  const [selected, select] = useState('');
  const current = sources?.find((s) => s.id === selected);
  const read = passages(current?.evidence ?? evidence, Boolean(sources));
  const cited = new Map<string, Set<Source>>();
  if (sources && !current) {
    for (const source of sources) {
      for (const item of source.evidence) {
        const key = passageKey(item);
        const group = cited.get(key) ?? new Set<Source>();
        group.add(source);
        cited.set(key, group);
      }
    }
  }
  const { t } = useTranslation('project');
  const explanationLabel = (s: Saying) =>
    s.language
      ? t('answer.analysisExplanationIn', {
          language: t(`languages.${s.language}`, { ns: 'knowledge' }),
        })
      : t('answer.analysisExplanation');
  return (
    <section className="answer-documents" aria-label={t('answer.documentsSay')} tabIndex={0}>
      {sources && (
        <label className="document-result-filter">
          <span>{agent('results.filter')}</span>
          <select value={current?.id ?? ''} onChange={(e) => select(e.target.value)}>
            <option value="">{agent('results.all')}</option>
            {sources.map(({ id, label }) => (
              <option key={id} value={id}>
                {label}
              </option>
            ))}
          </select>
          <span className="answer-notes-count" role="status">
            {read.length}
          </span>
        </label>
      )}
      <ul key={current?.id ?? ''}>
        {read.map((passage) => (
          <li key={passage.key} className="answer-document">
            <div className="answer-document-terms">
              {passage.terms.map((term) => (
                <span key={term.about} className="answer-document-term">
                  {term.about && <strong>{term.about}</strong>}
                  {term.kinds.map((kind) => (
                    <span key={kind} className="answer-documents-kind" data-kind={kind}>
                      {t(`answer.statementKind.${kind}`)}
                    </span>
                  ))}
                </span>
              ))}
            </div>
            {passage.quote ? (
              <DocumentQuote text={passage.quote} />
            ) : (
              // No quote: the analysis' words are the passage's, said to be the analysis'.
              passage.sayings.map((s) => (
                <div key={s.text} className="answer-document-saying">
                  <small>{explanationLabel(s)}</small>
                  <p lang={s.language}>{s.text}</p>
                </div>
              ))
            )}
            {passage.quote &&
              passage.sayings.map((s) =>
                // In another script than the quote (an English document read in Korean),
                // the analysis' words are the only ones the reader reads: shown, not folded.
                scriptOf(s.text) !== scriptOf(passage.quote) ? (
                  <div key={s.text} className="answer-document-saying">
                    <small>{explanationLabel(s)}</small>
                    <p lang={s.language}>{s.text}</p>
                  </div>
                ) : (
                  <details key={s.text} className="answer-document-explanation">
                    <summary>{explanationLabel(s)}</summary>
                    <p lang={s.language}>{s.text}</p>
                  </details>
                ),
              )}
            <span className="answer-document-source">
              <FileText size={12} aria-hidden="true" />
              {t('answer.documentAt', { document: passage.document, segment: passage.segment + 1 })}
            </span>
            {cited.has(passage.key) && (
              <details className="document-result-links">
                <summary>
                  {agent('results.related', { count: cited.get(passage.key)!.size })}
                </summary>
                <ul>
                  {[...cited.get(passage.key)!].map((s) => (
                    <li key={s.id}>{s.label}</li>
                  ))}
                </ul>
              </details>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}
