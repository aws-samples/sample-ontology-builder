import { useMutation, useQueryClient } from '@tanstack/react-query';
import { AnimatePresence, motion, useReducedMotion } from 'motion/react';
import {
  ArrowLeft,
  BookA,
  Check,
  Filter as FilterIcon,
  Link2,
  RefreshCw,
  Replace,
  Sigma,
  Sparkles,
  Wrench,
} from 'lucide-react';
import { useMemo, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Dialog } from '../../components/Dialog';
import {
  describeChange,
  knowledgeApi,
  reviewReading,
  tableTitle,
  type Change,
  type KnowledgeSnapshot,
  type MetricKnowledge,
  type ReviewedImpact,
} from '../../lib/knowledge';
import { questionsApi, type FixDraft, type FixKind, type Question } from '../../lib/questions';
import { keys } from '../../lib/query-keys';
import { ImpactView } from '../source/ImpactView';
import './answer-fix.css';

// "고치기" under an answer (BRIEF U5): the person says what kind of thing is wrong,
// Claude fills that form from the answer (answer_fix.py, choosing only among what the
// knowledge holds), the person checks it, sees this question's answer before and after
// with the impact on the questions asked before, and applies it or leaves it for review.
// The result is an ordinary change set.

const KINDS: { kind: FixKind; icon: ReactNode }[] = [
  { kind: 'rule', icon: <FilterIcon size={16} /> },
  { kind: 'metric', icon: <Sigma size={16} /> },
  { kind: 'term', icon: <BookA size={16} /> },
  { kind: 'synonym', icon: <Replace size={16} /> },
  { kind: 'meaning', icon: <Link2 size={16} /> },
];
const OPS = [
  { op: 'not in', key: 'notIn' },
  { op: 'in', key: 'in' },
  { op: '=', key: 'eq' },
  { op: '!=', key: 'ne' },
] as const;
const AGGREGATIONS = ['sum', 'count', 'count_distinct', 'avg', 'min', 'max', 'median'] as const;
const STEPS = ['pick', 'form', 'review'] as const;
type Step = (typeof STEPS)[number];

/** The form's fields, one set for every kind; each kind reads the ones it needs. */
type Fields = {
  metric: string;
  column: string;
  op: string;
  values: string;
  aggregation: string;
  divideBy: string;
  term: string;
  meaning: string;
  table: string;
  target: string;
  words: string;
  items: string[];
  name: string;
  evidence: string;
};
const BLANK: Fields = {
  metric: '',
  column: '',
  op: 'not in',
  values: '',
  aggregation: '',
  divideBy: '',
  term: '',
  meaning: '',
  table: '',
  target: '',
  words: '',
  items: [],
  name: '',
  evidence: '',
};
const list = (text: string) =>
  text
    .split(',')
    .map((w) => w.trim())
    .filter(Boolean);

/** The metrics the answer read, then the other metrics of their tables. */
function metricsOf(snapshot: KnowledgeSnapshot, question: Question): MetricKnowledge[] {
  const used = (question.answer?.spec?.measures ?? []).map((m) => m.metric).filter(Boolean);
  const tables = new Set(snapshot.metrics.filter((m) => used.includes(m.id)).map((m) => m.table));
  return [
    ...snapshot.metrics.filter((m) => used.includes(m.id)),
    ...snapshot.metrics.filter((m) => tables.has(m.table) && !used.includes(m.id)),
  ];
}

/** The fields a filled change says (the first of the draft). */
export function fieldsOf(change: Change | undefined, said: string): Fields {
  const fields = { ...BLANK, evidence: said };
  if (!change) return fields;
  switch (change.kind) {
    case 'metric.update': {
      const added = change.filters?.at(-1);
      return {
        ...fields,
        metric: change.metric,
        aggregation: change.aggregation ?? '',
        column: added?.column ?? change.target_column ?? '',
        op: added?.op ?? 'not in',
        values: added ? [added.value].flat().join(', ') : '',
        divideBy: change.divide_by ?? '',
        target: change.synonyms ? `metric:${change.metric}` : '',
        words: change.synonyms?.join(', ') ?? '',
      };
    }
    case 'term.add': {
      const refer = change.term.refers[0];
      return {
        ...fields,
        term: change.term.term,
        meaning: change.term.meaning,
        table: refer?.table ?? '',
        column: refer?.column ?? '',
        values: refer?.values?.join(', ') ?? '',
      };
    }
    case 'term.update':
      return { ...fields, target: `term:${change.term}`, words: change.synonyms?.join(', ') ?? '' };
    case 'concept.update':
      return {
        ...fields,
        target: `concept:${change.concept}`,
        words: change.synonyms?.join(', ') ?? '',
      };
    case 'meaning.link':
      return {
        ...fields,
        items: [
          ...change.metrics.map((m) => `metric:${m}`),
          ...change.terms.map((w) => `term:${w}`),
          ...change.concepts.map((c) => `concept:${c}`),
        ],
        name: Object.values(change.labels ?? {})[0] ?? '',
        evidence: change.evidence[0] ?? said,
      };
    default:
      return fields;
  }
}

/** What Claude had read of the documents, when its words are in the form: what it filled, or
 * what it said, given as a link's evidence. They are kept to those who may read it all; none:
 * the form is the person's own. */
export function readWith(draft: FixDraft | null, kind: FixKind | null): string[] | undefined {
  if (!draft) return undefined;
  const said = kind === 'meaning' && !!draft.said;
  return draft.changes.length || said ? (draft.read_with ?? []) : undefined;
}

/** The changes the fields mean for `kind`; none until the form says enough. */
export function changesOf(kind: FixKind, f: Fields, snapshot: KnowledgeSnapshot): Change[] {
  const metric = snapshot.metrics.find((m) => m.id === f.metric);
  switch (kind) {
    case 'rule': {
      if (!metric || !f.column || !list(f.values).length) return [];
      const many = f.op === 'in' || f.op === 'not in';
      const condition = {
        column: f.column,
        op: f.op,
        value: many ? list(f.values) : list(f.values)[0],
      };
      return [
        {
          kind: 'metric.update',
          metric: metric.id,
          filters: [...metric.filters, condition] as never,
        },
      ];
    }
    case 'metric': {
      if (!metric) return [];
      const update: Record<string, string> = {};
      if (f.aggregation && f.aggregation !== metric.aggregation) update.aggregation = f.aggregation;
      if (f.column && f.column !== metric.target_column) update.target_column = f.column;
      if (f.divideBy && f.divideBy !== metric.id) update.divide_by = f.divideBy;
      return Object.keys(update).length
        ? [{ kind: 'metric.update', metric: metric.id, ...update } as Change]
        : [];
    }
    case 'term':
      if (!f.term.trim() || !f.meaning.trim()) return [];
      return [
        {
          kind: 'term.add',
          term: {
            term: f.term.trim(),
            meaning: f.meaning.trim(),
            synonyms: [],
            refers: f.table
              ? [
                  {
                    table: f.table,
                    ...(f.column ? { column: f.column } : {}),
                    ...(f.column && list(f.values).length ? { values: list(f.values) } : {}),
                  },
                ]
              : [],
            source: '',
            added_by: '',
            added_at: new Date().toISOString(),
          },
        },
      ];
    case 'synonym': {
      const words = list(f.words);
      const [what, id] = [
        f.target.slice(0, f.target.indexOf(':')),
        f.target.split(':').slice(1).join(':'),
      ];
      if (!words.length || !id) return [];
      if (what === 'metric') {
        const m = snapshot.metrics.find((x) => x.id === id);
        return m
          ? [
              {
                kind: 'metric.update',
                metric: id,
                synonyms: [...new Set([...m.synonyms, ...words])],
              },
            ]
          : [];
      }
      if (what === 'term') {
        const w = snapshot.terms?.find((x) => x.term === id);
        return w
          ? [{ kind: 'term.update', term: id, synonyms: [...new Set([...w.synonyms, ...words])] }]
          : [];
      }
      const c = snapshot.concepts?.find((x) => x.name === id);
      return c
        ? [
            {
              kind: 'concept.update',
              concept: id,
              synonyms: [...new Set([...c.synonyms, ...words])],
            },
          ]
        : [];
    }
    case 'meaning': {
      const of = (what: string) =>
        f.items.filter((i) => i.startsWith(`${what}:`)).map((i) => i.slice(what.length + 1));
      if (f.items.length < 2 || !f.name.trim() || !f.evidence.trim()) return [];
      return [
        {
          kind: 'meaning.link',
          meaning: 'new',
          labels: { [snapshot.base_language ?? 'ko']: f.name.trim() },
          metrics: of('metric'),
          terms: of('term'),
          concepts: of('concept'),
          evidence: [f.evidence.trim()],
          decided_by: '',
          decided_at: new Date().toISOString(),
        },
      ];
    }
  }
}

function Steps({ step }: { step: Step }) {
  const { t } = useTranslation('project');
  const at = STEPS.indexOf(step);
  return (
    <ol className="fix-steps" aria-label={t('fix.steps')}>
      {STEPS.map((s, i) => (
        <li key={s} data-state={i < at ? 'done' : i === at ? 'now' : 'next'}>
          <span className="fix-step-dot">{i < at ? <Check size={11} /> : i + 1}</span>
          {t(`fix.step.${s}`)}
        </li>
      ))}
      <motion.span
        className="fix-steps-rail"
        aria-hidden="true"
        animate={{ scaleX: at / (STEPS.length - 1) }}
        transition={{ type: 'spring', stiffness: 220, damping: 28 }}
      />
    </ol>
  );
}

function Select({
  label,
  value,
  onChange,
  options,
  filled,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  options: { value: string; label: string }[];
  filled?: boolean;
}) {
  const { t } = useTranslation('project');
  return (
    <label className="fix-field" data-filled={filled || undefined}>
      <span>{label}</span>
      <select value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">{t('fix.choose')}</option>
        {options.map((o) => (
          <option key={o.value} value={o.value}>
            {o.label}
          </option>
        ))}
      </select>
    </label>
  );
}

function Text({
  label,
  value,
  onChange,
  placeholder,
  filled,
  long,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
  filled?: boolean;
  long?: boolean;
}) {
  return (
    <label className="fix-field" data-filled={filled || undefined}>
      <span>{label}</span>
      {long ? (
        <textarea
          rows={2}
          value={value}
          placeholder={placeholder}
          onChange={(e) => onChange(e.target.value)}
        />
      ) : (
        <input value={value} placeholder={placeholder} onChange={(e) => onChange(e.target.value)} />
      )}
    </label>
  );
}

/** The form of one kind, its fields as Claude filled them marked until changed. */
function FixForm({
  kind,
  fields,
  filled,
  set,
  snapshot,
  question,
}: {
  kind: FixKind;
  fields: Fields;
  filled: ReadonlySet<keyof Fields>;
  set: (field: keyof Fields, value: string | string[]) => void;
  snapshot: KnowledgeSnapshot;
  question: Question;
}) {
  const { t } = useTranslation('project');
  const metrics = useMemo(() => metricsOf(snapshot, question), [snapshot, question]);
  const metric = snapshot.metrics.find((m) => m.id === fields.metric);
  const tableOf = (id: string) => snapshot.tables.find((x) => x.id === id);
  const metricTable = metric ? tableOf(metric.table) : undefined;
  const termTable = tableOf(fields.table);
  const columnOptions = (table = metricTable) =>
    (table?.columns ?? []).map((c) => ({ value: c.name, label: c.label || c.name }));
  const valuesSeen = (table = metricTable) =>
    table?.columns.find((c) => c.name === fields.column)?.values ?? [];
  const metricOptions = metrics.map((m) => {
    const table = tableOf(m.table);
    return { value: m.id, label: table ? `${m.label} · ${tableTitle(table)}` : m.label };
  });
  // The answer's tables first, then every other table the person may read: a word's column
  // may be on a table the answer did not read (a film's rating, for a genre's count).
  const read = new Set(metrics.map((m) => m.table));
  const tables = [
    ...snapshot.tables.filter((x) => read.has(x.id)),
    ...snapshot.tables.filter((x) => !read.has(x.id)),
  ];
  const near = (c: { bindings: { table: string }[] }) => c.bindings.some((b) => read.has(b.table));
  const named = [
    ...metricOptions.map((o) => ({ ...o, value: `metric:${o.value}` })),
    ...(snapshot.terms ?? []).map((w) => ({ value: `term:${w.term}`, label: w.term })),
    ...[...(snapshot.concepts ?? [])]
      .sort((a, b) => Number(near(b)) - Number(near(a)))
      .map((c) => ({ value: `concept:${c.name}`, label: c.label })),
  ];
  const is = (field: keyof Fields) => filled.has(field);
  const values = (table = metricTable) => {
    const seen = valuesSeen(table);
    return (
      <>
        <Text
          label={t('fix.field.values')}
          value={fields.values}
          onChange={(v) => set('values', v)}
          placeholder={seen.slice(0, 4).join(', ')}
          filled={is('values')}
        />
        {seen.length > 0 && (
          <p className="fix-values-seen">
            {seen.slice(0, 12).map((v) => (
              <button
                key={v}
                type="button"
                onClick={() => set('values', [...new Set([...list(fields.values), v])].join(', '))}
              >
                {v}
              </button>
            ))}
          </p>
        )}
      </>
    );
  };
  switch (kind) {
    case 'rule':
      return (
        <>
          <Select
            label={t('fix.field.metric')}
            value={fields.metric}
            onChange={(v) => set('metric', v)}
            options={metricOptions}
            filled={is('metric')}
          />
          <div className="fix-row">
            <Select
              label={t('fix.field.column')}
              value={fields.column}
              onChange={(v) => set('column', v)}
              options={columnOptions()}
              filled={is('column')}
            />
            <Select
              label={t('fix.field.op')}
              value={fields.op}
              onChange={(v) => set('op', v)}
              options={OPS.map((o) => ({ value: o.op, label: t(`fix.op.${o.key}`) }))}
              filled={is('op')}
            />
          </div>
          {fields.column && values()}
        </>
      );
    case 'metric':
      return (
        <>
          <Select
            label={t('fix.field.metric')}
            value={fields.metric}
            onChange={(v) => set('metric', v)}
            options={metricOptions}
            filled={is('metric')}
          />
          <div className="fix-row">
            <Select
              label={t('fix.field.aggregation')}
              value={fields.aggregation}
              onChange={(v) => set('aggregation', v)}
              options={AGGREGATIONS.map((a) => ({ value: a, label: t(`fix.aggregation.${a}`) }))}
              filled={is('aggregation')}
            />
            <Select
              label={t('fix.field.target')}
              value={fields.column}
              onChange={(v) => set('column', v)}
              options={columnOptions()}
              filled={is('column')}
            />
          </div>
          <Select
            label={t('fix.field.divideBy')}
            value={fields.divideBy}
            onChange={(v) => set('divideBy', v)}
            options={metricOptions.filter((o) => o.value !== fields.metric)}
            filled={is('divideBy')}
          />
        </>
      );
    case 'term':
      return (
        <>
          <Text
            label={t('fix.field.term')}
            value={fields.term}
            onChange={(v) => set('term', v)}
            filled={is('term')}
          />
          <Text
            label={t('fix.field.meaning')}
            value={fields.meaning}
            onChange={(v) => set('meaning', v)}
            filled={is('meaning')}
            long
          />
          <div className="fix-row">
            <Select
              label={t('fix.field.table')}
              value={fields.table}
              onChange={(v) => set('table', v)}
              options={tables.map((x) => ({ value: x.id, label: tableTitle(x) }))}
              filled={is('table')}
            />
            <Select
              label={t('fix.field.column')}
              value={fields.column}
              onChange={(v) => set('column', v)}
              options={columnOptions(termTable)}
              filled={is('column')}
            />
          </div>
          {fields.column && values(termTable)}
        </>
      );
    case 'synonym':
      return (
        <>
          <Select
            label={t('fix.field.named')}
            value={fields.target}
            onChange={(v) => set('target', v)}
            options={named}
            filled={is('target')}
          />
          <Text
            label={t('fix.field.words')}
            value={fields.words}
            onChange={(v) => set('words', v)}
            placeholder={t('fix.field.wordsPlaceholder')}
            filled={is('words')}
          />
        </>
      );
    case 'meaning':
      return (
        <>
          <fieldset className="fix-items" data-filled={is('items') || undefined}>
            <legend>{t('fix.field.items')}</legend>
            {named.map((o) => (
              <label key={o.value}>
                <input
                  type="checkbox"
                  checked={fields.items.includes(o.value)}
                  onChange={(e) =>
                    set(
                      'items',
                      e.target.checked
                        ? [...fields.items, o.value]
                        : fields.items.filter((i) => i !== o.value),
                    )
                  }
                />
                {o.label}
              </label>
            ))}
          </fieldset>
          <Text
            label={t('fix.field.name')}
            value={fields.name}
            onChange={(v) => set('name', v)}
            filled={is('name')}
          />
          <Text
            label={t('fix.field.evidence')}
            value={fields.evidence}
            onChange={(v) => set('evidence', v)}
            filled={is('evidence')}
          />
        </>
      );
  }
}

/** "고치기": the button under an answer, and the sheet it opens. */
export function AnswerFix({
  question,
  snapshot,
  initialKind,
  open: controlled,
  onClose,
}: {
  question: Question;
  snapshot: KnowledgeSnapshot;
  /** The kind to start from (a gap's), already chosen. */
  initialKind?: FixKind | null;
  /** Opened from elsewhere (the gap queue): no button of its own. */
  open?: boolean;
  onClose?: () => void;
}) {
  const { t } = useTranslation('project');
  const reduced = useReducedMotion();
  const client = useQueryClient();
  const projectId = question.project_id ?? snapshot.project_id;
  const [own, setOpen] = useState(false);
  const open = controlled ?? own;
  const [step, setStep] = useState<Step>('pick');
  const [kind, setKind] = useState<FixKind | null>(initialKind ?? null);
  const [note, setNote] = useState('');
  const [fields, setFields] = useState<Fields>(BLANK);
  const [filled, setFilled] = useState<ReadonlySet<keyof Fields>>(new Set());
  const [draft, setDraft] = useState<FixDraft | null>(null);
  const [reading, setReading] = useState<ReviewedImpact | null>(null);
  const [allowed, setAllowed] = useState(false);
  const fill = useMutation({
    mutationFn: (chosen: FixKind) =>
      questionsApi.fix(projectId, question.id, { kind: chosen, note }),
    onSuccess: (made) => {
      setDraft(made);
      const said = fieldsOf(made.changes[0], made.said);
      setFields(said);
      setFilled(
        new Set(
          (Object.keys(said) as (keyof Fields)[]).filter((k) =>
            k === 'items' ? said.items.length > 0 : said[k] !== BLANK[k] && k !== 'evidence',
          ),
        ),
      );
      setStep('form');
    },
  });
  // A kind chosen is filled at once: the person checks what Claude chose, or fills it.
  const choose = (chosen: FixKind) => {
    setKind(chosen);
    setDraft(null);
    setFields(BLANK);
    setFilled(new Set());
    setStep('form');
    fill.mutate(chosen);
  };
  const changes = kind ? changesOf(kind, fields, snapshot) : [];
  const send = useMutation({
    mutationFn: (apply: boolean) =>
      knowledgeApi.propose(projectId, {
        title: t('fix.title', { question: question.question.slice(0, 60) }),
        changes,
        apply,
        read_with: readWith(draft, kind),
        ...(apply && reading ? reviewReading(reading) : {}),
      }),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: keys.knowledge.all(projectId) });
    },
  });
  const close = () => {
    setOpen(false);
    onClose?.();
    setStep('pick');
    setKind(initialKind ?? null);
    setNote('');
    setFields(BLANK);
    setFilled(new Set());
    setDraft(null);
    setReading(null);
    fill.reset();
    send.reset();
  };
  const set = (field: keyof Fields, value: string | string[]) => {
    setFields((f) => ({ ...f, [field]: value }));
    setFilled((was) => new Set([...was].filter((k) => k !== field)));
  };
  const motionOf = reduced
    ? {}
    : {
        initial: { opacity: 0, y: 12, filter: 'blur(4px)' },
        animate: { opacity: 1, y: 0, filter: 'blur(0px)' },
        exit: { opacity: 0, y: -8, filter: 'blur(4px)' },
        transition: { type: 'spring' as const, stiffness: 260, damping: 30 },
      };
  return (
    <>
      {controlled === undefined && (
        <button type="button" className="answer-fix" onClick={() => setOpen(true)}>
          <Wrench size={13} aria-hidden="true" />
          <span>{t('fix.open')}</span>
        </button>
      )}
      <Dialog open={open} title={t('fix.sheet')} onClose={close} className="fix-sheet" wide>
        {open && (
          <div className="fix-body">
            <p className="fix-question">
              <span>{t('fix.from')}</span> {question.question}
            </p>
            <Steps step={step} />
            <AnimatePresence mode="wait" initial={false}>
              {step === 'pick' && (
                <motion.section key="pick" className="fix-stage" {...motionOf}>
                  <Text
                    label={t('fix.note')}
                    value={note}
                    onChange={setNote}
                    placeholder={t('fix.notePlaceholder')}
                    long
                  />
                  <h3>{t('fix.what')}</h3>
                  <div className="fix-kinds" role="radiogroup" aria-label={t('fix.what')}>
                    {KINDS.map(({ kind: k, icon }, i) => (
                      <motion.button
                        key={k}
                        type="button"
                        role="radio"
                        aria-checked={kind === k}
                        className="fix-kind"
                        data-on={kind === k || undefined}
                        onClick={() => choose(k)}
                        initial={reduced ? false : { opacity: 0, y: 8 }}
                        animate={{ opacity: 1, y: 0 }}
                        transition={{ delay: reduced ? 0 : i * 0.04 }}
                        whileHover={reduced ? undefined : { y: -2 }}
                      >
                        <span className="fix-kind-icon" aria-hidden="true">
                          {icon}
                        </span>
                        <strong>{t(`fix.kind.${k}.label`)}</strong>
                        <small>{t(`fix.kind.${k}.hint`)}</small>
                        {initialKind === k && <em className="fix-kind-from">{t('fix.fromGap')}</em>}
                      </motion.button>
                    ))}
                  </div>
                  <p className="fix-pick-hint">{t('fix.pickHint')}</p>
                </motion.section>
              )}
              {step === 'form' && kind && (
                <motion.section key="form" className="fix-stage" {...motionOf}>
                  <h3>{t(`fix.kind.${kind}.label`)}</h3>
                  <p className="fix-guide">{t(`fix.kind.${kind}.guide`)}</p>
                  {fill.isPending ? (
                    <div className="fix-filling" role="status">
                      <span className="fix-shimmer" aria-hidden="true" />
                      <span className="fix-shimmer" aria-hidden="true" />
                      <span className="fix-shimmer short" aria-hidden="true" />
                      <p>
                        <Sparkles size={13} aria-hidden="true" /> {t('fix.filling')}
                      </p>
                    </div>
                  ) : draft && draft.changes.length > 0 ? (
                    <div className="fix-said">
                      <Sparkles size={13} aria-hidden="true" />
                      <span>
                        {draft.said}
                        <small>{t('fix.check')}</small>
                      </span>
                    </div>
                  ) : draft?.suggested ? (
                    <div className="fix-said" data-suggest>
                      <Sparkles size={13} aria-hidden="true" />
                      <span>
                        {draft.said}
                        <button type="button" onClick={() => choose(draft.suggested!)}>
                          {t('fix.useKind', { kind: t(`fix.kind.${draft.suggested}.label`) })}
                        </button>
                      </span>
                    </div>
                  ) : (
                    (draft || fill.isError) && (
                      <div className="fix-said" data-empty>
                        <span>
                          {draft?.refused || draft?.said || t('fix.unfilled')}
                          <small>{t('fix.byHand')}</small>
                        </span>
                      </div>
                    )
                  )}
                  <div className="fix-form" hidden={fill.isPending || Boolean(draft?.suggested)}>
                    <FixForm
                      kind={kind}
                      fields={fields}
                      filled={filled}
                      set={set}
                      snapshot={snapshot}
                      question={question}
                    />
                  </div>
                  {changes.length > 0 && (
                    <ul className="fix-changes">
                      {changes.map((c, i) => (
                        <li key={i}>{describeChange(c, snapshot)}</li>
                      ))}
                    </ul>
                  )}
                  <div className="fix-actions">
                    <button type="button" className="fix-quiet" onClick={() => setStep('pick')}>
                      <ArrowLeft size={14} aria-hidden="true" />
                      {t('fix.back')}
                    </button>
                    <button
                      type="button"
                      className="fix-quiet"
                      disabled={fill.isPending}
                      onClick={() => choose(kind)}
                    >
                      <RefreshCw size={14} aria-hidden="true" />
                      {t('fix.refill')}
                    </button>
                    <button
                      type="button"
                      className="fix-primary"
                      disabled={!changes.length}
                      onClick={() => setStep('review')}
                    >
                      {t('fix.preview')}
                    </button>
                  </div>
                </motion.section>
              )}
              {step === 'review' && kind && (
                <motion.section key="review" className="fix-stage" {...motionOf}>
                  <ul className="fix-changes">
                    {changes.map((c, i) => (
                      <li key={i}>{describeChange(c, snapshot)}</li>
                    ))}
                  </ul>
                  <ImpactView
                    projectId={projectId}
                    changes={changes}
                    focus={question.id}
                    onAllowed={setAllowed}
                    onRead={setReading}
                  />
                  {send.isSuccess ? (
                    <motion.p
                      className="fix-done"
                      role="status"
                      initial={reduced ? false : { scale: 0.96, opacity: 0 }}
                      animate={{ scale: 1, opacity: 1 }}
                    >
                      <Check size={15} aria-hidden="true" />
                      {send.data.status === 'applied'
                        ? t('fix.applied', { version: send.data.applied_version ?? '' })
                        : t('fix.proposed')}
                    </motion.p>
                  ) : (
                    <div className="fix-actions">
                      <button
                        type="button"
                        className="fix-quiet"
                        disabled={send.isPending}
                        onClick={() => setStep('form')}
                      >
                        <ArrowLeft size={14} aria-hidden="true" />
                        {t('fix.edit')}
                      </button>
                      <button
                        type="button"
                        className="fix-quiet"
                        disabled={send.isPending}
                        onClick={() => send.mutate(false)}
                      >
                        {t('fix.leave')}
                      </button>
                      <button
                        type="button"
                        className="fix-primary"
                        disabled={!allowed || !reading || send.isPending}
                        onClick={() => send.mutate(true)}
                      >
                        <Check size={14} aria-hidden="true" />
                        {t('fix.apply')}
                      </button>
                    </div>
                  )}
                  {send.isError && (
                    <p className="form-error" role="alert">
                      {send.error.message}
                    </p>
                  )}
                </motion.section>
              )}
            </AnimatePresence>
          </div>
        )}
      </Dialog>
    </>
  );
}
