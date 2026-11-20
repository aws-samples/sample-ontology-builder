import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { AnimatePresence, motion, useReducedMotion } from 'motion/react';
import { ChevronDown, EyeOff, RefreshCw, ScanSearch, Sparkles, Wrench } from 'lucide-react';
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { request } from '../../lib/api';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import { questionsApi, type FixKind, type Question } from '../../lib/questions';
import { AnswerFix } from './AnswerFix';
import './gap-queue.css';

// The gap queue (application/questions/gap_queue.py): questions the knowledge did not
// answer well, grouped by what they ask, each said as the knowledge it lacks. An editor
// opens the fix of a group (AnswerFix, on its newest question) or sets it aside with why.

type SignalKind =
  'passed_on' | 'asked_back' | 'not_answered' | 'asked_again' | 'assumed' | 'unhelpful';
type Asked = { id: string; question: string; asked_at: string; signals: SignalKind[] };
type Gap = {
  key: string;
  questions: Asked[];
  signals: Record<string, number>;
  missing: string;
  fix: FixKind | null;
  set_aside: { reason: string; by: string; at: string } | null;
};
type Queue = { built_at: string; days: number; read: number; signalled: number; gaps: Gap[] };

const gapsOf = (projectId: string) => `/projects/${encodeURIComponent(projectId)}/gaps`;
const QUEUE = (projectId: string) => ['project', projectId, 'gaps'] as const;

function GapCard({
  gap,
  index,
  projectId,
  onFix,
}: {
  gap: Gap;
  index: number;
  projectId: string;
  onFix: (gap: Gap) => void;
}) {
  const { t } = useTranslation('project');
  const client = useQueryClient();
  const reduced = useReducedMotion();
  const [asking, setAsking] = useState(false);
  const [reason, setReason] = useState('');
  const aside = useMutation({
    mutationFn: () =>
      request<Queue>(`${gapsOf(projectId)}/${gap.key}/set-aside`, {
        method: 'POST',
        body: JSON.stringify({ reason: reason.trim() }),
      }),
    onSuccess: (queue) => client.setQueryData(QUEUE(projectId), queue),
  });
  return (
    <motion.li
      className="gap-card"
      layout={!reduced}
      initial={reduced ? false : { opacity: 0, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ delay: reduced ? 0 : Math.min(index, 8) * 0.04 }}
    >
      <header>
        <span className="gap-size">{t('gaps.size', { count: gap.questions.length })}</span>
        {gap.fix && <span className="gap-kind">{t(`fix.kind.${gap.fix}.label`)}</span>}
        <span className="gap-signals">
          {Object.entries(gap.signals).map(([s, n]) => (
            <small key={s} data-signal={s}>
              {t(`gaps.signal.${s as SignalKind}`)} {n}
            </small>
          ))}
        </span>
      </header>
      <p className="gap-missing">
        {gap.missing ? (
          <>
            <Sparkles size={13} aria-hidden="true" />
            {gap.missing}
          </>
        ) : (
          <span className="gap-unsaid">{t('gaps.unsaid')}</span>
        )}
      </p>
      <details className="gap-questions">
        <summary>
          {gap.questions[0]?.question}
          {gap.questions.length > 1 && (
            <small> {t('gaps.more', { count: gap.questions.length - 1 })}</small>
          )}
          <ChevronDown size={13} aria-hidden="true" />
        </summary>
        <ul>
          {gap.questions.map((q) => (
            <li key={q.id}>{q.question}</li>
          ))}
        </ul>
      </details>
      <AnimatePresence initial={false}>
        {asking ? (
          <motion.form
            key="reason"
            className="gap-reason"
            initial={reduced ? false : { opacity: 0, height: 0 }}
            animate={{ opacity: 1, height: 'auto' }}
            exit={{ opacity: 0, height: 0 }}
            onSubmit={(e) => {
              e.preventDefault();
              if (reason.trim()) aside.mutate();
            }}
          >
            <input
              aria-label={t('gaps.reason')}
              placeholder={t('gaps.reasonPlaceholder')}
              value={reason}
              onChange={(e) => setReason(e.target.value)}
            />
            <button type="submit" disabled={!reason.trim() || aside.isPending}>
              {t('gaps.setAside')}
            </button>
            <button type="button" onClick={() => setAsking(false)}>
              {t('gaps.cancel')}
            </button>
          </motion.form>
        ) : (
          <motion.div key="actions" className="gap-actions">
            <button type="button" className="gap-fix" onClick={() => onFix(gap)}>
              <Wrench size={13} aria-hidden="true" />
              {t('gaps.fix')}
            </button>
            <button type="button" onClick={() => setAsking(true)}>
              <EyeOff size={13} aria-hidden="true" />
              {t('gaps.setAsideWithReason')}
            </button>
          </motion.div>
        )}
      </AnimatePresence>
    </motion.li>
  );
}

const SIGNALS: SignalKind[] = [
  'not_answered',
  'asked_back',
  'asked_again',
  'passed_on',
  'assumed',
  'unhelpful',
];
const PHASES = ['reading', 'grouping', 'saying'] as const;

/** Cards drawn while there is nothing yet to show. */
function Skeleton({ count }: { count: number }) {
  return (
    <ul className="gap-list" aria-hidden="true">
      {Array.from({ length: count }, (_, i) => (
        <li key={i} className="gap-card gap-skeleton">
          <span className="fix-shimmer short" />
          <span className="fix-shimmer" />
          <span className="fix-shimmer short" />
        </li>
      ))}
    </ul>
  );
}

/** What gathering does while it runs, said a step at a time. */
function Gathering() {
  const { t } = useTranslation('project');
  const [at, setAt] = useState(0);
  useEffect(() => {
    const timer = setInterval(() => setAt((n) => Math.min(n + 1, PHASES.length - 1)), 2500);
    return () => clearInterval(timer);
  }, []);
  return (
    <div className="gap-gathering" role="status">
      <ol>
        {PHASES.map((phase, i) => (
          <li key={phase} data-state={i < at ? 'done' : i === at ? 'now' : 'next'}>
            {t(`gaps.phase.${phase}`)}
          </li>
        ))}
      </ol>
      <Skeleton count={3} />
    </div>
  );
}

/** The queue, built on asking; the fix of a group opened on its newest question. */
export function GapQueue({
  projectId,
  snapshot,
}: {
  projectId: string;
  snapshot: KnowledgeSnapshot | undefined;
}) {
  const { t } = useTranslation('project');
  const client = useQueryClient();
  const [fixing, setFixing] = useState<{ question: Question; kind: FixKind | null } | null>(null);
  const queue = useQuery({
    queryKey: QUEUE(projectId),
    queryFn: () => request<Queue | null>(gapsOf(projectId)),
  });
  const build = useMutation({
    mutationFn: () => request<Queue>(`${gapsOf(projectId)}/build`, { method: 'POST' }),
    onSuccess: (built) => client.setQueryData(QUEUE(projectId), built),
  });
  const open = useMutation({
    mutationFn: async (gap: Gap) => ({
      question: await questionsApi.question(projectId, gap.questions[0].id),
      kind: gap.fix,
    }),
    onSuccess: setFixing,
  });
  const data = queue.data;
  const open_ = data?.gaps.filter((g) => !g.set_aside) ?? [];
  const aside = data?.gaps.filter((g) => g.set_aside) ?? [];
  return (
    <section className="gap-queue" aria-label={t('gaps.title')}>
      <header className="gap-queue-head">
        <div>
          <h3>{t('gaps.title')}</h3>
          {data && (
            <p>
              {t('gaps.summary', {
                days: data.days,
                signalled: data.signalled,
                groups: open_.length,
                at: new Date(data.built_at).toLocaleString(),
              })}
            </p>
          )}
        </div>
        {(data || build.isPending) && (
          <button
            type="button"
            className="gap-build"
            disabled={build.isPending}
            onClick={() => build.mutate()}
          >
            <RefreshCw size={14} className={build.isPending ? 'spinning' : ''} aria-hidden="true" />
            {build.isPending ? t('gaps.building') : t('gaps.rebuild')}
          </button>
        )}
      </header>
      {build.isError && (
        <p className="form-error" role="alert">
          {build.error.message}
        </p>
      )}
      {open.isError && (
        <p className="form-error" role="alert">
          {open.error.message}
        </p>
      )}
      {queue.isPending && <Skeleton count={2} />}
      {build.isPending && <Gathering />}
      {!queue.isPending && !data && !build.isPending && (
        <div className="gap-start">
          <span className="gap-start-icon" aria-hidden="true">
            <ScanSearch size={22} />
          </span>
          <strong>{t('gaps.startTitle')}</strong>
          <p>{t('gaps.startBody')}</p>
          <p className="gap-start-signals">
            {SIGNALS.map((signal) => (
              <small key={signal}>{t(`gaps.signal.${signal}`)}</small>
            ))}
          </p>
          <button type="button" className="gap-build" onClick={() => build.mutate()}>
            <Sparkles size={14} aria-hidden="true" />
            {t('gaps.startAction')}
          </button>
        </div>
      )}
      {data && !build.isPending && open_.length === 0 && (
        <p className="gap-empty">{t('gaps.none')}</p>
      )}
      <ul className="gap-list" hidden={build.isPending}>
        {open_.map((gap, i) => (
          <GapCard
            key={gap.key}
            gap={gap}
            index={i}
            projectId={projectId}
            onFix={(g) => open.mutate(g)}
          />
        ))}
      </ul>
      {aside.length > 0 && (
        <details className="gap-aside">
          <summary>{t('gaps.asideCount', { count: aside.length })}</summary>
          <ul>
            {aside.map((g) => (
              <li key={g.key}>
                <strong>{g.questions[0]?.question}</strong>
                <small>{t('gaps.asideReason', { reason: g.set_aside!.reason })}</small>
              </li>
            ))}
          </ul>
        </details>
      )}
      {fixing && snapshot && (
        <AnswerFix
          question={fixing.question}
          snapshot={snapshot}
          initialKind={fixing.kind}
          open
          onClose={() => setFixing(null)}
        />
      )}
    </section>
  );
}
