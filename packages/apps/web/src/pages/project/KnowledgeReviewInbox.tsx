import { keys } from '../../lib/query-keys';
import { useState, type ComponentProps } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { request } from '../../lib/api';
import { Button } from '../../components/Button';
import { EvidenceReview } from '../source/EvidenceReview';
import { KnowledgeReviewTools } from './KnowledgeReviewTools';
import { DocumentDetail } from '../documents/DocumentDetail';
import { Dialog } from '../../components/Dialog';
import { ImpactView } from '../source/ImpactView';
import type { Change, ReviewedImpact } from '../../lib/knowledge';
import { reviewReading } from '../../lib/knowledge';
import './knowledge-review-inbox.css';
import { ReviewLoading } from './ReviewLoading';
import { BookOpen, ChevronRight } from 'lucide-react';
import { PreparingMark } from '../../components/PreparingMark';
import { pickKept, type KeptTexts, type Picked } from '../../lib/display-text';
import { isAccessError } from '../../lib/query-access';
import { useProjectAccessEpoch } from '../../lib/useRealtime';
import { LoadError } from '../../components/LoadError';
import { serverMessage } from '../../lib/server-messages';

type ReviewCase = {
  id: string;
  question: string;
  target: string;
  revision: number;
  state: 'open' | 'prepared' | 'resolved' | 'deferred';
  candidates: number;
  current_decision: string;
  /** Its target's words in the project's languages, prepared when it was registered. */
  texts?: KeptTexts;
  superseded?: {
    reason: string;
    knowledge_version: number;
    previous_version: number | null;
    references: string[];
  };
};
type Candidate = {
  case_revision?: number;
  id: string;
  label: string;
  status: 'open' | 'adopted' | 'rejected' | 'separate';
  semantic_revision: number;
  support_revision: number;
  supports: number;
  contradictions: number;
  value: Record<string, unknown>;
  requires?: { target: string; case_id: string }[];
  /** Its words in the project's languages, prepared when it was registered. */
  texts?: KeptTexts;
  applicability?: {
    applicable: boolean;
    issues: { code: string; reference: string }[];
  };
};

function CandidateApplicability({ candidate }: { candidate: Candidate }) {
  const { t } = useTranslation('review');
  if (candidate.applicability?.applicable !== false) return null;
  const known = [
    'missing_denominator',
    'missing_table',
    'denominator_self',
    'denominator_table',
    'denominator_ratio',
    'superseded',
  ] as const;
  return (
    <div role="status">
      <strong>{t('registry.notApplicable')}</strong>
      <ul>
        {candidate.applicability.issues.map((issue, index) => {
          const code = known.find((value) => value === issue.code);
          return (
            <li key={index}>
              {code
                ? t(`registry.applicability.${code}`, { reference: issue.reference })
                : t('registry.notApplicable')}
            </li>
          );
        })}
      </ul>
    </div>
  );
}

/** A case's target as the reader reads it: its kept words in the screen's language. */
function caseTarget(item: ReviewCase): Picked {
  return pickKept({ label: item.target }, item.texts);
}

/** A candidate's meaning (else its description, else its name) as the reader reads it. */
function candidateText(candidate: Candidate): { text: string; picked: Picked } {
  const meaning = candidate.value.meaning ?? candidate.value.description;
  const picked = pickKept(
    { label: candidate.label, description: meaning == null ? '' : String(meaning) },
    candidate.texts,
  );
  return { text: picked.description || picked.label, picked };
}

function CandidateText({ candidate }: { candidate: Candidate }) {
  const { text, picked } = candidateText(candidate);
  return (
    <>
      <span lang={picked.language}>{text}</span>
      <PreparingMark picked={picked} />
    </>
  );
}
type Decision = {
  id: string;
  state: string;
  action: string;
  reason: string;
  by: string;
  knowledge_version?: number;
};

function base(project: string) {
  return `/projects/${encodeURIComponent(project)}/knowledge/review`;
}

export function KnowledgeReviewInbox(props: ComponentProps<typeof ReviewInbox>) {
  const epoch = useProjectAccessEpoch(props.projectId);
  return <ReviewInbox key={`${props.projectId}:${epoch}`} {...props} />;
}

/** Opens the exact definition selected in the shared decision list. */
export function KnowledgeReviewCase(props: ComponentProps<typeof ReviewCasePanel>) {
  const epoch = useProjectAccessEpoch(props.projectId);
  return (
    <section className="knowledge-review-inbox knowledge-review-case-view">
      <ReviewCasePanel key={`${props.projectId}:${epoch}:${props.id}`} {...props} />
    </section>
  );
}

function ReviewInbox({
  projectId,
  canEdit,
  observe = false,
  embedded = false,
}: {
  projectId: string;
  canEdit: boolean;
  observe?: boolean;
  embedded?: boolean;
}) {
  const { t } = useTranslation('review');
  const [after, setAfter] = useState('');
  const [showResolved, setShowResolved] = useState(false);
  const [showObservations, setShowObservations] = useState(false);
  const [selected, setSelected] = useState<string | null>(null);
  const list = useQuery({
    queryKey: keys.review.cases(projectId, after, showResolved, showObservations),
    queryFn: () =>
      request<{ items: ReviewCase[]; next: string | null }>(
        `${base(projectId)}/cases?after=${encodeURIComponent(after)}&include_resolved=${showResolved}&include_observations=${showObservations}`,
      ),
  });
  if (isAccessError(list.error))
    return <LoadError error={list.error} onRetry={() => void list.refetch()} />;
  /** Read, and there is nothing to choose from: no page before this one, no case on it. */
  const nothing = !after && list.data?.items.length === 0;
  return (
    <section className="knowledge-review-inbox" aria-label={t('registry.title')}>
      {!embedded && (
        <header className="knowledge-review-heading">
          <h2>{t('registry.title')}</h2>
          <p>{t('registry.intro')}</p>
        </header>
      )}
      {observe && <p role="status">{t('registry.observeNote')}</p>}
      {list.data && list.isFetching && (
        <ReviewLoading compact label={t('workspace.loading.refreshing')} />
      )}
      <div className="knowledge-review-toolbar">
        {!embedded && <EvidenceReview projectId={projectId} canEdit={canEdit} />}
        {!embedded && canEdit && <KnowledgeReviewTools projectId={projectId} />}
        <div className="knowledge-review-filters">
          <label className="knowledge-review-filter">
            <input
              type="checkbox"
              checked={showResolved}
              onChange={(event) => {
                setShowResolved(event.target.checked);
                setAfter('');
              }}
            />
            {t('registry.showResolved')}
          </label>
          <label className="knowledge-review-filter">
            <input
              type="checkbox"
              checked={showObservations}
              onChange={(event) => {
                setShowObservations(event.target.checked);
                setAfter('');
              }}
            />
            {t('registry.showObservations')}
          </label>
        </div>
      </div>
      <div className="knowledge-review-workspace">
        {list.isPending && !selected ? (
          <ReviewLoading label={t('workspace.loading.definitions')} />
        ) : nothing && !selected ? (
          <div className="knowledge-review-empty">
            <BookOpen size={22} strokeWidth={1.6} aria-hidden="true" />
            <h3>{t('registry.empty')}</h3>
            <p>{t(showResolved ? 'registry.emptyHint' : 'registry.emptyHintResolved')}</p>
          </div>
        ) : (
          <>
            <div className="knowledge-review-list-panel">
              {list.isPending && <ReviewLoading label={t('workspace.loading.definitions')} />}
              {list.isError && (
                <p role="alert" className="knowledge-review-list-note">
                  {t('registry.failed')}
                </p>
              )}
              {list.data?.items.length === 0 && (
                <p className="knowledge-review-list-note">{t('registry.empty')}</p>
              )}
              <ul className="knowledge-review-cases" aria-label={t('registry.caseList')}>
                {list.data?.items.map((item) => (
                  <li key={item.id}>
                    <button
                      type="button"
                      aria-current={selected === item.id ? 'true' : undefined}
                      onClick={() => setSelected(item.id)}
                    >
                      <strong>{caseTarget(item).label || item.question}</strong>
                      <PreparingMark picked={caseTarget(item)} />
                      <span className="knowledge-review-case-meta">
                        <span>{t('registry.alternatives', { count: item.candidates })}</span>
                        <span data-state={item.state}>
                          {t(`registry.state.${item.superseded ? 'superseded' : item.state}`)}
                        </span>
                      </span>
                      <ChevronRight size={16} aria-hidden="true" />
                    </button>
                  </li>
                ))}
              </ul>
              {(after || list.data?.next) && (
                <nav className="knowledge-review-pagination" aria-label={t('registry.caseList')}>
                  <Button variant="secondary" disabled={!after} onClick={() => setAfter('')}>
                    {t('registry.first')}
                  </Button>
                  <Button
                    variant="secondary"
                    disabled={!list.data?.next}
                    onClick={() => setAfter(list.data?.next ?? '')}
                  >
                    {t('registry.next')}
                  </Button>
                </nav>
              )}
            </div>
            <div className="knowledge-review-detail">
              {selected ? (
                <ReviewCasePanel
                  key={selected}
                  projectId={projectId}
                  id={selected}
                  canEdit={canEdit}
                />
              ) : (
                <div className="knowledge-review-empty">
                  <h3>{t('registry.selectCase')}</h3>
                  <p>{t('registry.selectCaseHint')}</p>
                </div>
              )}
            </div>
          </>
        )}
      </div>
    </section>
  );
}

function ReviewCasePanel({
  projectId,
  id,
  canEdit,
}: {
  projectId: string;
  id: string;
  canEdit: boolean;
}) {
  const { t } = useTranslation('review');
  const client = useQueryClient();
  const [choice, setChoice] = useState<Candidate | null>(null);
  const [after, setAfter] = useState('');
  const [chosenRevision, setChosenRevision] = useState<number | null>(null);
  const [dependencies, setDependencies] = useState<Record<string, Candidate>>({});
  const [reason, setReason] = useState('');
  const [decision, setDecision] = useState<Decision | null>(null);
  const [operation, setOperation] = useState(() => crypto.randomUUID());
  const [sourceCandidate, setSourceCandidate] = useState<Candidate | null>(null);
  const item = useQuery({
    queryKey: keys.review.case(projectId, id, after),
    refetchInterval: 15000,
    queryFn: () =>
      request<{
        case: ReviewCase;
        candidates: Candidate[];
        next: string | null;
        decision?: Decision;
      }>(`${base(projectId)}/cases/${encodeURIComponent(id)}?after=${encodeURIComponent(after)}`),
  });
  const selected = item.data?.candidates.find((candidate) => candidate.id === choice?.id) ?? choice;
  const activeDecision = decision ?? item.data?.decision;
  const missingDependency = selected?.requires?.some(
    (need) => !need.case_id || !dependencies[need.case_id],
  );
  const stale = chosenRevision != null && chosenRevision !== item.data?.case.revision;
  /** Decided, and waiting to be applied: applying it is the step that is left. */
  const applying =
    canEdit && item.data?.case.state === 'prepared' && activeDecision?.state === 'prepared';
  const prepare = useMutation({
    mutationFn: async (action: string) => {
      const candidates = [
        ...(selected ? [selected] : []),
        ...(action === 'adopt' ? Object.values(dependencies) : []),
      ];
      return request<Decision>(`${base(projectId)}/cases/${encodeURIComponent(id)}/decisions`, {
        method: 'POST',
        body: JSON.stringify({
          revision: chosenRevision ?? item.data!.case.revision,
          action,
          ...(action === 'reject' ? { rejection_scope: 'project' } : {}),
          reason,
          operation_id: operation,
          selected: candidates.map((candidate) => ({
            id: candidate.id,
            semantic_revision: candidate.semantic_revision,
            support_revision: candidate.support_revision,
            case_revision: candidate.case_revision,
          })),
        }),
      });
    },
    onSuccess: async (value) => {
      setDecision(value);
      setChoice(null);
      setChosenRevision(null);
      setDependencies({});
      setOperation(crypto.randomUUID());
      await client.invalidateQueries({ queryKey: keys.review.cases(projectId) });
      await client.invalidateQueries({ queryKey: keys.review.history(projectId, id) });
      await item.refetch();
    },
  });
  const accessError = [item.error, prepare.error].find(isAccessError);
  if (accessError)
    return (
      <LoadError
        error={accessError}
        onRetry={() => {
          void item.refetch().then((result) => {
            if (result.isSuccess) prepare.reset();
          });
        }}
      />
    );
  return (
    <article aria-label={t('registry.detail')}>
      {item.isError && <p role="alert">{String(item.error)}</p>}
      {item.isPending && <ReviewLoading label={t('registry.loading')} />}
      {item.data && (
        <h3>
          {item.data.case.target
            ? t('registry.caseQuestion', { name: caseTarget(item.data.case).label })
            : item.data.case.question}
          <PreparingMark picked={caseTarget(item.data.case)} />
        </h3>
      )}
      {item.data?.case.superseded && (
        <p role="status">
          {t(
            item.data.case.superseded.reason === 'analysis_replaced'
              ? 'registry.analysisSupersededNote'
              : 'registry.supersededNote',
            { version: item.data.case.superseded.knowledge_version },
          )}
        </p>
      )}
      {item.data?.candidates.map((candidate) => (
        <div className="knowledge-review-alternative" key={candidate.id}>
          <label>
            <input
              type="radio"
              name={`case-${id}`}
              checked={choice?.id === candidate.id}
              disabled={!canEdit}
              onChange={() => {
                setChoice(candidate);
                setOperation(crypto.randomUUID());
                setChosenRevision(item.data!.case.revision);
                setDecision(null);
                setDependencies({});
              }}
            />
            <span>
              <CandidateText candidate={candidate} />
            </span>
          </label>
          <CandidateFields value={candidate.value} />
          <CandidateApplicability candidate={candidate} />
          <div className="knowledge-review-evidence">
            <p>
              {t('registry.sourcesCount', { count: candidate.supports })} ·{' '}
              {t('registry.contradictionsCount', { count: candidate.contradictions })} ·{' '}
              {t(`registry.state.${candidate.status}`)}
            </p>
            <Button variant="secondary" onClick={() => setSourceCandidate(candidate)}>
              {t('registry.sources')}
            </Button>
          </div>
        </div>
      ))}
      {item.data?.next && (
        <Button variant="secondary" onClick={() => setAfter(item.data?.next ?? '')}>
          {t('registry.moreAlternatives')}
        </Button>
      )}
      {after && (
        <Button variant="secondary" onClick={() => setAfter('')}>
          {t('registry.first')}
        </Button>
      )}
      {selected && (
        <p>
          {t('registry.selected')}: <CandidateText candidate={selected} />
        </p>
      )}
      {selected?.requires?.map((need) =>
        need.case_id ? (
          <DependencyChoice
            key={need.case_id}
            projectId={projectId}
            id={need.case_id}
            target={need.target}
            selected={dependencies[need.case_id]?.id ?? ''}
            onSelect={(candidate) => {
              setDependencies((previous) => ({ ...previous, [need.case_id]: candidate }));
              setOperation(crypto.randomUUID());
            }}
          />
        ) : (
          <p key={need.target} role="alert">
            {need.target}: {t('registry.missingDependency')}
          </p>
        ),
      )}
      {canEdit && (
        <label>
          {t('registry.reason')}
          <textarea
            value={reason}
            onChange={(event) => {
              setReason(event.target.value);
              setOperation(crypto.randomUUID());
            }}
          />
        </label>
      )}
      {stale && <p role="alert">{t('registry.changed')}</p>}
      {canEdit && (
        <div className="knowledge-review-decisions">
          <Button
            variant={applying ? 'secondary' : 'primary'}
            disabled={
              stale ||
              !choice ||
              selected?.status === 'rejected' ||
              selected?.status === 'separate' ||
              selected?.applicability?.applicable === false ||
              item.data?.case.superseded != null ||
              Object.values(dependencies).some(
                (candidate) => candidate.applicability?.applicable === false,
              ) ||
              missingDependency ||
              !reason.trim() ||
              prepare.isPending
            }
            onClick={() => prepare.mutate('adopt')}
          >
            {t('registry.adopt')}
          </Button>
          <Button
            variant="secondary"
            disabled={stale || !choice || !reason.trim() || prepare.isPending}
            onClick={() => prepare.mutate('reject')}
          >
            {t('registry.reject')}
          </Button>
          <Button
            variant="secondary"
            disabled={stale || !choice || !reason.trim() || prepare.isPending}
            onClick={() => prepare.mutate('separate')}
          >
            {t('registry.separate')}
          </Button>
          <Button
            variant="ghost"
            disabled={stale || !reason.trim() || prepare.isPending}
            onClick={() => prepare.mutate('defer')}
          >
            {t('registry.defer')}
          </Button>
          <Button
            variant="ghost"
            disabled={stale || !reason.trim() || prepare.isPending}
            onClick={() => prepare.mutate('reopen')}
          >
            {t('registry.reopen')}
          </Button>
        </div>
      )}
      {prepare.isError && <p role="alert">{String(prepare.error)}</p>}
      {applying && <DecisionApply projectId={projectId} decision={activeDecision} />}
      {decision?.state === 'applied' && <p role="status">{t('registry.recorded')}</p>}
      {sourceCandidate && (
        <CandidateSources
          key={`${sourceCandidate.id}:${sourceCandidate.support_revision}`}
          projectId={projectId}
          id={sourceCandidate.id}
          revision={sourceCandidate.support_revision}
        />
      )}
      <DecisionHistory projectId={projectId} id={id} />
      {selected && (
        <CandidateSuggestions
          key={selected.id}
          projectId={projectId}
          id={selected.id}
          canEdit={canEdit}
        />
      )}
    </article>
  );
}

function describe(value: unknown): string {
  if (Array.isArray(value)) return value.map(describe).join(', ');
  if (value && typeof value === 'object') {
    const row = value as Record<string, unknown>;
    if ('op' in row) return `${row.column ?? ''} ${row.op} ${describe(row.value)}`;
    return Object.values(row)
      .filter((item) => item != null)
      .map(describe)
      .join(' · ');
  }
  return value == null ? '-' : String(value);
}

function CandidateFields({ value }: { value: Record<string, unknown> }) {
  const { t } = useTranslation('review');
  const fields = [
    'aggregation',
    'target_column',
    'filters',
    'time_column',
    'divide_by',
    'refers',
    'synonyms',
    'domain',
    'range',
  ] as const;
  return (
    <dl className="knowledge-review-fields">
      {fields
        .filter(
          (field) =>
            value[field] != null && (!Array.isArray(value[field]) || value[field].length > 0),
        )
        .map((field) => (
          <div key={field}>
            <dt>{t(`registry.fields.${field}`)}</dt>
            <dd>{describe(value[field])}</dd>
          </div>
        ))}
    </dl>
  );
}

type Relation = 'possible_same' | 'related' | 'different_scope' | 'conflict' | 'separate';
function CandidateSuggestions({
  projectId,
  id,
  canEdit,
}: {
  projectId: string;
  id: string;
  canEdit: boolean;
}) {
  const { t } = useTranslation('review');
  const client = useQueryClient();
  const [reason, setReason] = useState('');
  const [relation, setRelation] = useState<Relation>('related');
  const suggestions = useQuery({
    queryKey: keys.review.suggestions(projectId, id),
    queryFn: () =>
      request<{
        items: {
          other_candidate_id: string;
          reasons: string[];
          other: Candidate;
          comparison_basis: string;
          judgment: { relation: Relation; reason: string; revision: number; basis: string } | null;
        }[];
      }>(`${base(projectId)}/candidates/${encodeURIComponent(id)}/suggestions`),
  });
  const compare = useMutation({
    mutationFn: (other: string) =>
      request<{ reasons: string[] }>(
        `${base(projectId)}/candidates/${encodeURIComponent(id)}/compare`,
        {
          method: 'POST',
          body: JSON.stringify({ other_candidate_id: other }),
        },
      ),
  });
  const save = useMutation({
    mutationFn: (item: NonNullable<typeof suggestions.data>['items'][number]) =>
      request(`${base(projectId)}/candidates/${encodeURIComponent(id)}/comparison-decisions`, {
        method: 'POST',
        body: JSON.stringify({
          other_candidate_id: item.other_candidate_id,
          basis: item.comparison_basis,
          revision: item.judgment?.revision ?? 0,
          relation,
          reason,
        }),
      }),
    onSuccess: async () => {
      await suggestions.refetch();
      await client.invalidateQueries({ queryKey: keys.review.tools(projectId) });
    },
  });
  const accessError = [suggestions.error, compare.error, save.error].find(isAccessError);
  if (accessError)
    return (
      <LoadError
        error={accessError}
        onRetry={() => {
          void suggestions.refetch().then((result) => {
            if (result.isSuccess) {
              compare.reset();
              save.reset();
            }
          });
        }}
      />
    );
  return (
    <aside>
      <h4>{t('registry.suggestions')}</h4>
      {canEdit && (
        <>
          <label>
            {t('registry.comparisonReason')}
            <textarea value={reason} onChange={(event) => setReason(event.target.value)} />
          </label>
          <select
            aria-label={t('registry.saveComparison')}
            value={relation}
            onChange={(event) => setRelation(event.target.value as Relation)}
          >
            {(['possible_same', 'related', 'different_scope', 'conflict', 'separate'] as const).map(
              (value) => (
                <option key={value} value={value}>
                  {t(`registry.relation.${value}`)}
                </option>
              ),
            )}
          </select>
        </>
      )}
      <ul>
        {suggestions.data?.items.map((item) => (
          <li key={item.other_candidate_id}>
            <p>
              <CandidateText candidate={item.other} />
            </p>
            <p>{item.reasons.map((reason) => serverMessage(reason) ?? reason).join(' ')}</p>
            {item.judgment && (
              <p>
                {t(`registry.relation.${item.judgment.relation}`)}: {item.judgment.reason}
                {item.judgment.basis !== item.comparison_basis && ` · ${t('registry.changed')}`}
              </p>
            )}
            {canEdit && (
              <>
                <Button
                  variant="secondary"
                  disabled={compare.isPending}
                  onClick={() => compare.mutate(item.other_candidate_id)}
                >
                  {t('registry.compare')}
                </Button>
                <Button
                  variant="secondary"
                  disabled={save.isPending || !reason.trim()}
                  onClick={() => save.mutate(item)}
                >
                  {t('registry.saveComparison')}
                </Button>
              </>
            )}
          </li>
        ))}
      </ul>
      {compare.data && <p role="status">{compare.data.reasons.join(' ')}</p>}
      {(compare.isError || save.isError || suggestions.isError) && (
        <p role="alert">{String(compare.error ?? save.error ?? suggestions.error)}</p>
      )}
      {save.isSuccess && <p role="status">{t('registry.recorded')}</p>}
    </aside>
  );
}

function DecisionApply({ projectId, decision }: { projectId: string; decision: Decision }) {
  const { t } = useTranslation('review');
  const client = useQueryClient();
  const [reading, setReading] = useState<ReviewedImpact | null>(null);
  const [allowed, setAllowed] = useState(false);
  const preview = useQuery({
    queryKey: keys.review.impact(projectId, decision.id),
    queryFn: () =>
      request<{ base_version: number; impact_token: string; summary: string; changes: Change[] }>(
        `${base(projectId)}/decisions/${encodeURIComponent(decision.id)}/impact`,
      ),
  });
  const apply = useMutation({
    mutationFn: () =>
      request<Decision>(`${base(projectId)}/decisions/${encodeURIComponent(decision.id)}/apply`, {
        method: 'POST',
        body: JSON.stringify({
          ...(reading
            ? reviewReading(reading)
            : {
                base_version: preview.data!.base_version,
                impact_token: preview.data!.impact_token,
              }),
        }),
      }),
    // Applied, a knowledge version is published: every read it decides is read again.
    onSuccess: async () => {
      await Promise.all([
        client.invalidateQueries({ queryKey: keys.review.all(projectId) }),
        client.invalidateQueries({ queryKey: keys.knowledge.all(projectId) }),
      ]);
    },
  });
  const accessError = [preview.error, apply.error].find(isAccessError);
  if (accessError)
    return (
      <LoadError
        error={accessError}
        onRetry={() => {
          void preview.refetch().then((result) => {
            if (result.isSuccess) apply.reset();
          });
        }}
      />
    );
  return (
    <div>
      <h4>{t('registry.impact')}</h4>
      {preview.data && <p>{preview.data.summary}</p>}
      {preview.data && preview.data.base_version > 0 && (
        <ImpactView
          projectId={projectId}
          changes={preview.data.changes}
          onAllowed={setAllowed}
          onRead={setReading}
        />
      )}
      <Button
        disabled={
          !preview.data ||
          (preview.data.base_version > 0 && (!allowed || !reading)) ||
          apply.isPending ||
          apply.isSuccess
        }
        onClick={() => apply.mutate()}
      >
        {t('registry.confirm')}
      </Button>
      {(preview.isError || apply.isError) && (
        <p role="alert">{String(preview.error ?? apply.error)}</p>
      )}
      {apply.isSuccess && <p role="status">{t('registry.applied')}</p>}
    </div>
  );
}

function CandidateSources({
  projectId,
  id,
  revision,
}: {
  projectId: string;
  id: string;
  revision: number;
}) {
  const { t } = useTranslation('review');
  const [after, setAfter] = useState('');
  const [documentId, setDocumentId] = useState('');
  const { t: evidenceText } = useTranslation('knowledge');
  const sources = useQuery({
    queryKey: keys.review.sources(projectId, id, revision, after),
    queryFn: () =>
      request<{
        items: {
          observation_id: string;
          source_id: string;
          polarity: string;
          references: string[];
          availability: {
            reference: string;
            name: string;
            document_id: string;
            analysis_version?: number;
            state: 'available' | 'withdrawn' | 'missing' | 'excluded' | 'unverified';
          }[];
        }[];
        next: string | null;
      }>(
        `${base(projectId)}/candidates/${encodeURIComponent(id)}/sources?revision=${revision}&after=${encodeURIComponent(after)}`,
      ),
  });
  if (isAccessError(sources.error))
    return <LoadError error={sources.error} onRetry={() => void sources.refetch()} />;
  return (
    <aside aria-label={t('registry.sources')}>
      <h4>{t('registry.sources')}</h4>
      <ul>
        {sources.data?.items.map((source) => (
          <li key={source.observation_id}>
            {source.availability.length === 0 && source.source_id}
            <ul>
              {source.availability.map((reference) => (
                <li key={reference.reference}>
                  {reference.name || reference.document_id} ·{' '}
                  {evidenceText(`evidence.source.${reference.state}`)}
                  {reference.analysis_version != null &&
                    ` · ${evidenceText('evidence.analysis', { version: reference.analysis_version })}`}
                  {reference.state === 'available' && (
                    <Button
                      variant="secondary"
                      onClick={() => setDocumentId(reference.document_id)}
                    >
                      {t('registry.sources')}
                    </Button>
                  )}
                </li>
              ))}
            </ul>
          </li>
        ))}
      </ul>
      {sources.isError && <p role="alert">{String(sources.error)}</p>}
      <Dialog
        open={!!documentId}
        title={t('registry.sources')}
        onClose={() => setDocumentId('')}
        wide
      >
        {documentId && (
          <DocumentDetail
            projectId={projectId}
            documentId={documentId}
            canEdit={false}
            onBack={() => setDocumentId('')}
          />
        )}
      </Dialog>
      <Button variant="secondary" disabled={!after} onClick={() => setAfter('')}>
        {t('registry.first')}
      </Button>
      <Button
        variant="secondary"
        disabled={!sources.data?.next}
        onClick={() => setAfter(sources.data?.next ?? '')}
      >
        {t('registry.moreSources')}
      </Button>
    </aside>
  );
}

function DependencyChoice({
  projectId,
  id,
  target,
  selected,
  onSelect,
}: {
  projectId: string;
  id: string;
  target: string;
  selected: string;
  onSelect: (candidate: Candidate) => void;
}) {
  const { t } = useTranslation('review');
  const [after, setAfter] = useState('');
  const choices = useQuery({
    queryKey: keys.review.dependency(projectId, id, after),
    queryFn: () =>
      request<{
        case: ReviewCase;
        candidates: Candidate[];
        next: string | null;
        decision?: Decision;
      }>(`${base(projectId)}/cases/${encodeURIComponent(id)}?after=${encodeURIComponent(after)}`),
  });
  if (isAccessError(choices.error))
    return <LoadError error={choices.error} onRetry={() => void choices.refetch()} />;
  return (
    <fieldset>
      <legend>{t('registry.requires', { name: target })}</legend>
      {choices.data?.candidates.map((candidate) => (
        <label key={candidate.id}>
          <input
            type="radio"
            name={`dependency-${id}`}
            checked={selected === candidate.id}
            disabled={candidate.status === 'rejected' || candidate.status === 'separate'}
            onChange={() => onSelect(candidate)}
          />
          <CandidateText candidate={candidate} />
        </label>
      ))}
      {choices.data?.next && (
        <Button variant="secondary" onClick={() => setAfter(choices.data?.next ?? '')}>
          {t('registry.moreAlternatives')}
        </Button>
      )}
      {after && (
        <Button variant="secondary" onClick={() => setAfter('')}>
          {t('registry.first')}
        </Button>
      )}
    </fieldset>
  );
}

function DecisionHistory({ projectId, id }: { projectId: string; id: string }) {
  const { t } = useTranslation('review');
  const [after, setAfter] = useState('');
  const history = useQuery({
    queryKey: keys.review.history(projectId, id, after),
    queryFn: () =>
      request<{ items: Decision[]; next: string | null }>(
        `${base(projectId)}/cases/${encodeURIComponent(id)}/history?after=${encodeURIComponent(after)}`,
      ),
  });
  if (isAccessError(history.error))
    return <LoadError error={history.error} onRetry={() => void history.refetch()} />;
  return (
    <details>
      <summary>{t('registry.history')}</summary>
      <ul>
        {history.data?.items.map((item) => (
          <li key={item.id}>
            {item.by}: {item.reason}
          </li>
        ))}
      </ul>
      {history.isError && <p role="alert">{String(history.error)}</p>}
      <Button
        variant="secondary"
        disabled={!history.data?.next}
        onClick={() => setAfter(history.data?.next ?? '')}
      >
        {t('registry.next')}
      </Button>
      {after && (
        <Button variant="secondary" onClick={() => setAfter('')}>
          {t('registry.first')}
        </Button>
      )}
    </details>
  );
}
