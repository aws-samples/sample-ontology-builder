import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { LoadError } from '../../components/LoadError';
import { LoaderMark } from '../../components/LoaderMark';
import {
  improvementApi,
  type ImprovementReport,
  type ImprovementProposal,
} from '../../lib/evaluation-improvements';
import { evaluationKeys } from '../../lib/evaluations';
import { jobError } from '../../lib/jobs';
import './evaluation-improvements.css';

export function EvaluationImprovements({
  projectId,
  runId,
  canEdit,
  onReference,
  onRun,
}: {
  projectId: string;
  runId: string;
  canEdit: boolean;
  onReference?: (id: string) => void;
  onRun?: (id: string) => void;
}) {
  const { t } = useTranslation('evaluation');
  const [offset, setOffset] = useState(0);
  const [proposalPages, setProposalPages] = useState(['']);
  const [allProposals, setAllProposals] = useState(false);
  const [selected, setSelected] = useState('');
  const [showSources, setShowSources] = useState(false);
  const [budget, setBudget] = useState('');
  const [modelCases, setModelCases] = useState<string[]>([]);
  const [copied, setCopied] = useState('');
  const cache = useQueryClient();
  const key = [...evaluationKeys.run(projectId, runId), 'improvements'];
  const read = useQuery({
    queryKey: [...key, offset, proposalPages.at(-1)],
    queryFn: () => improvementApi.report(projectId, runId, offset, proposalPages.at(-1)),
    placeholderData: keepPreviousData,
  });
  const refresh = () => cache.invalidateQueries({ queryKey: evaluationKeys.all(projectId) });
  const diagnosisCases = modelCases.length
    ? modelCases.filter((id) => read.data?.generation_case_ids.includes(id))
    : (read.data?.diagnoses
        .filter((d) => read.data!.generation_case_ids.includes(d.case_id))
        .slice(0, 5)
        .map((d) => d.case_id) ?? []);
  const model = useMutation({
    mutationFn: (retry: boolean) =>
      improvementApi.diagnose(projectId, runId, {
        run_revision: read.data!.run_revision,
        case_ids: diagnosisCases,
        max_usd: Number(budget),
        retry,
      }),
    onSuccess: refresh,
  });
  if (read.isError) return <LoadError error={read.error} onRetry={() => void read.refetch()} />;
  if (!read.data)
    return (
      <div className="improvement-loading" role="status">
        <LoaderMark />
        {t('improvements.loading')}
      </div>
    );
  const report = read.data;
  return (
    <section className="improvement-workbench" aria-label={t('improvements.title')}>
      <header className="improvement-toolbar">
        <div>
          <h3>{t('improvements.title')}</h3>
          <p>{t('improvements.intro')}</p>
          <small>
            {t('improvements.split', {
              generation: report.generation_count,
              holdout: report.holdout_count,
            })}
          </small>
        </div>
        {canEdit && (
          <div className="improvement-controls">
            <label>
              {t('improvements.budget')}
              <input
                aria-label={t('improvements.budget')}
                type="number"
                min="0.01"
                max="1"
                step="0.01"
                value={budget}
                onChange={(e) => setBudget(e.target.value)}
              />
            </label>
            <Button
              variant="secondary"
              disabled={
                model.isPending || read.isFetching || !Number(budget) || !diagnosisCases.length
              }
              onClick={() => model.mutate(false)}
            >
              {t('improvements.model')}
            </Button>
            <Button onClick={() => setShowSources((v) => !v)}>
              {t('improvements.sourceDraft')}
            </Button>
          </div>
        )}
      </header>
      {model.error && (
        <div>
          <p role="alert" className="form-error">
            {model.error.message}
          </p>
          <Button
            variant="secondary"
            disabled={
              model.isPending || read.isFetching || !Number(budget) || !diagnosisCases.length
            }
            onClick={() => model.mutate(true)}
          >
            {t('improvements.retryModel')}
          </Button>
        </div>
      )}
      {report.model_diagnosis && (
        <details className="improvement-model">
          <summary>{t('improvements.modelResult')}</summary>
          {Array.isArray(report.model_diagnosis.diagnoses) &&
            report.model_diagnosis.diagnoses.map((d, i) => (
              <p key={i}>{typeof d?.rationale === 'string' ? d.rationale : ''}</p>
            ))}
        </details>
      )}
      {showSources && (
        <SourceDraft
          projectId={projectId}
          report={report}
          onCreated={(id) => {
            setSelected(id);
            setShowSources(false);
            void refresh();
          }}
        />
      )}
      <div className="improvement-columns">
        <section aria-label={t('improvements.observations')}>
          <h4>{t('improvements.observations')}</h4>
          {report.diagnoses.map((d) => (
            <article key={d.case_id} className="improvement-observation">
              <strong>{d.question}</strong>
              {canEdit && report.generation_case_ids.includes(d.case_id) && (
                <label>
                  <input
                    type="checkbox"
                    checked={modelCases.includes(d.case_id)}
                    disabled={modelCases.length >= 5 && !modelCases.includes(d.case_id)}
                    onChange={(e) =>
                      setModelCases((ids) =>
                        e.target.checked
                          ? [...ids, d.case_id]
                          : ids.filter((id) => id !== d.case_id),
                      )
                    }
                  />
                  {t('improvements.model')}
                </label>
              )}
              <div className="improvement-tags">
                <span>{t(`improvements.kind.${d.kind}`)}</span>
                <span>{t(`improvements.certainty.${d.certainty}`)}</span>
              </div>
              <p>{jobError(d.rationale)}</p>
              {d.kind === 'product' && (
                <Button
                  variant="secondary"
                  onClick={() => {
                    void navigator.clipboard
                      ?.writeText(`${d.question}\n${jobError(d.rationale)}`)
                      .then(() => setCopied(d.case_id))
                      .catch(() => setCopied(''));
                  }}
                >
                  {copied === d.case_id ? t('improvements.copied') : t('improvements.copyIssue')}
                </Button>
              )}
              {d.missing_evidence.length > 0 && <small>{t('improvements.missing')}</small>}
              {canEdit && onReference && d.kind === 'reference' && (
                <Button variant="secondary" onClick={() => onReference(d.case_id)}>
                  {t('improvements.editReference')}
                </Button>
              )}
            </article>
          ))}
          <nav className="decision-pages">
            <Button
              variant="secondary"
              disabled={!offset}
              onClick={() => setOffset((n) => Math.max(0, n - 20))}
            >
              {t('previous')}
            </Button>
            <Button
              variant="secondary"
              disabled={report.next == null}
              onClick={() => setOffset(report.next!)}
            >
              {t('next')}
            </Button>
          </nav>
        </section>
        <section aria-label={t('improvements.proposals')}>
          <h4>{t('improvements.proposals')}</h4>
          {!report.proposals.length && (
            <p className="field-hint">{t('improvements.noProposals')}</p>
          )}
          {(allProposals ? report.proposals : report.proposals.slice(0, 3)).map((p) => (
            <button
              key={String(p.key)}
              type="button"
              className="improvement-proposal-row"
              aria-pressed={selected === String(p.key).replace('PROPOSAL:', '')}
              onClick={() => setSelected(String(p.key).replace('PROPOSAL:', ''))}
            >
              <strong>{String(p.title)}</strong>
              <span>
                {t(`improvements.state.${String(p.state)}`, { defaultValue: String(p.state) })}
              </span>
            </button>
          ))}
          {!allProposals && (report.proposals.length > 3 || report.proposal_next) && (
            <Button variant="secondary" onClick={() => setAllProposals(true)}>
              {t('allResults')}
            </Button>
          )}
          {allProposals && (
            <nav className="decision-pages">
              <Button
                variant="secondary"
                disabled={proposalPages.length === 1}
                onClick={() => setProposalPages((p) => p.slice(0, -1))}
              >
                {t('previous')}
              </Button>
              <Button
                variant="secondary"
                disabled={!report.proposal_next}
                onClick={() => setProposalPages((p) => [...p, report.proposal_next!])}
              >
                {t('next')}
              </Button>
            </nav>
          )}
          {selected && (
            <ProposalDetail
              key={selected}
              projectId={projectId}
              runId={runId}
              id={selected}
              canEdit={canEdit}
              onRun={onRun}
            />
          )}
        </section>
      </div>
    </section>
  );
}

function SourceDraft({
  projectId,
  report,
  onCreated,
}: {
  projectId: string;
  report: ImprovementReport;
  onCreated: (id: string) => void;
}) {
  const { t } = useTranslation('evaluation');
  const [words, setWords] = useState('');
  const [after, setAfter] = useState('');
  const [document, setDocument] = useState('');
  const [cursor, setCursor] = useState('');
  const documents = useQuery({
    queryKey: [...evaluationKeys.all(projectId), 'independent-documents', words, after],
    queryFn: () => improvementApi.documents(projectId, words, after),
  });
  const candidates = useQuery({
    queryKey: [...evaluationKeys.all(projectId), 'independent-candidates', document, cursor],
    queryFn: () => improvementApi.candidates(projectId, document, cursor),
    enabled: !!document,
  });
  const make = useMutation({
    mutationFn: (candidateId: string) =>
      improvementApi.draft(projectId, {
        run_id: report.run_id,
        run_revision: report.run_revision,
        document_id: document,
        candidate_id: candidateId,
        cursor,
        case_ids: report.generation_case_ids,
      }),
    onSuccess: (value) => onCreated(value.id),
  });
  return (
    <section className="improvement-source">
      <h4>{t('improvements.independent')}</h4>
      <p className="field-hint">{t('improvements.independentHint')}</p>
      <input
        type="search"
        placeholder={t('improvements.findDocument')}
        value={words}
        onChange={(e) => {
          setWords(e.target.value);
          setAfter('');
          setDocument('');
          setCursor('');
        }}
      />
      <select
        aria-label={t('improvements.independent')}
        value={document}
        onChange={(e) => {
          setDocument(e.target.value);
          setCursor('');
        }}
      >
        <option value="">{t('improvements.chooseDocument')}</option>
        {documents.data?.documents.map((d) => (
          <option key={d.id} value={d.id}>
            {d.name}
          </option>
        ))}
      </select>
      {documents.data?.next && (
        <Button
          variant="secondary"
          onClick={() => {
            setAfter(documents.data!.next!);
            setDocument('');
            setCursor('');
          }}
        >
          {t('next')}
        </Button>
      )}
      {!!document && candidates.isPending && (
        <div className="improvement-loading" role="status">
          <LoaderMark />
          {t('improvements.loading')}
        </div>
      )}
      {(make.error || candidates.error || documents.error) && (
        <p role="alert" className="form-error">
          {(make.error || candidates.error || documents.error)?.message}
        </p>
      )}
      {!candidates.isError &&
        candidates.data?.candidates.map((c) => (
          <div key={c.id} className="improvement-candidate">
            <strong>{c.title}</strong>
            <ChangeText changes={c.changes} />
            <Button
              disabled={make.isPending || !report.generation_case_ids.length}
              onClick={() => make.mutate(c.id)}
            >
              {t('improvements.saveDraft')}
            </Button>
          </div>
        ))}
      {candidates.data?.next && (
        <Button variant="secondary" onClick={() => setCursor(candidates.data!.next!)}>
          {t('next')}
        </Button>
      )}
      {candidates.data && !candidates.data.candidates.length && (
        <p>{t('improvements.noDefinitions')}</p>
      )}
    </section>
  );
}

function ProposalDetail({
  projectId,
  runId,
  id,
  canEdit,
  onRun,
}: {
  projectId: string;
  runId: string;
  id: string;
  canEdit: boolean;
  onRun?: (id: string) => void;
}) {
  const { t } = useTranslation('evaluation');
  const cache = useQueryClient();
  const [reason, setReason] = useState('');
  const [showQuote, setShowQuote] = useState(false);
  const [scan, setScan] = useState('10');
  const [usd, setUsd] = useState('1');
  const [showEvidence, setShowEvidence] = useState(false);
  const [showHistory, setShowHistory] = useState(false);
  const [liveComparison, setLiveComparison] = useState(false);
  const [projectScope, setProjectScope] = useState(false);
  const key = [...evaluationKeys.all(projectId), 'improvement', id];
  const read = useQuery({ queryKey: key, queryFn: () => improvementApi.proposal(projectId, id) });
  const evidence = useQuery({
    queryKey: [...key, 'evidence'],
    queryFn: () => improvementApi.evidence(projectId, id),
    enabled: showEvidence,
  });
  const history = useQuery({
    queryKey: [...key, 'history'],
    queryFn: () => improvementApi.history(projectId, id),
    enabled: showHistory,
  });
  const status = useQuery({
    queryKey: [...key, 'verification'],
    queryFn: () => improvementApi.verification(projectId, id),
    enabled: !!read.data?.verification_id,
    refetchInterval: read.data?.state === 'verifying' ? 5000 : false,
  });
  const quote = useQuery({
    queryKey: [...key, 'quote', scan, usd],
    queryFn: () => improvementApi.quote(projectId, id, Number(scan) * 1024 ** 3, Number(usd)),
    enabled: showQuote && Number(scan) > 0 && Number(usd) > 0,
  });
  const action = useMutation({
    mutationFn: async (kind: 'defer' | 'reject' | 'reopen' | 'verify' | 'apply' | 'rebase') => {
      const revision = read.data!.revision;
      if (kind === 'rebase') return improvementApi.rebase(projectId, id, revision, runId);
      if (kind === 'verify')
        return improvementApi.verify(projectId, id, {
          revision,
          quote_digest: quote.data!.digest,
          max_scan_bytes: quote.data!.max_scan_bytes,
          max_model_usd: quote.data!.max_model_usd,
          acknowledge_live_comparison: liveComparison,
        });
      if (kind === 'apply')
        return improvementApi.apply(projectId, id, {
          revision,
          evaluation_id: status.data!.evaluation_id,
          evaluation_revision: status.data!.evaluation_revision!,
          confirm_project_scope: projectScope,
        });
      return improvementApi.decide(projectId, id, { revision, action: kind, reason });
    },
    onSettled: () => void cache.invalidateQueries({ queryKey: evaluationKeys.all(projectId) }),
  });
  if (read.isError) return <LoadError error={read.error} onRetry={() => void read.refetch()} />;
  if (!read.data)
    return (
      <div className="improvement-loading" role="status">
        <LoaderMark />
      </div>
    );
  const proposal = read.data;
  const blockers = status.data?.blockers ?? [];
  return (
    <article className="improvement-detail">
      <h4>{proposal.title}</h4>
      <p>{jobError(proposal.rationale)}</p>
      <span>{t(`improvements.state.${status.data?.proposal.state ?? proposal.state}`)}</span>
      <ChangeText changes={proposal.changes} />
      <div className="evaluation-actions">
        <Button variant="secondary" onClick={() => setShowEvidence((v) => !v)}>
          {t('improvements.evidence')}
        </Button>
        <Button variant="secondary" onClick={() => setShowHistory((v) => !v)}>
          {t('improvements.history')}
        </Button>
        {proposal.verification_id && onRun && (
          <Button variant="secondary" onClick={() => onRun(proposal.verification_id)}>
            {t('improvements.viewValidation')}
          </Button>
        )}
      </div>
      {showEvidence &&
        !evidence.isError &&
        evidence.data?.map((source, i) => (
          <section key={i}>
            <strong>
              {source.name} · {source.version}
            </strong>
            {source.quotes.map((q, n) => (
              <blockquote key={n}>{q.quote}</blockquote>
            ))}
          </section>
        ))}
      {showHistory &&
        history.data?.map((item) => (
          <p key={item.revision}>
            {t(`improvements.state.${item.state}`)} · {item.decided_by} {jobError(item.reason)}
          </p>
        ))}
      {blockers.map((b) => (
        <p key={b} className="field-hint">
          {t(`improvements.blockers.${b}`, { defaultValue: t('improvements.needsReview') })}
        </p>
      ))}
      {status.data?.warnings.map((b) => (
        <p key={b} className="field-hint">
          {t(`improvements.blockers.${b}`, { defaultValue: t('improvements.needsReview') })}
        </p>
      ))}
      {canEdit && !['applying', 'applied'].includes(proposal.state) && (
        <>
          <label>
            {t('improvements.reason')}
            <textarea value={reason} onChange={(e) => setReason(e.target.value)} />
          </label>
          <div className="evaluation-actions">
            {(['defer', 'reject', 'reopen'] as const).map((kind) => (
              <Button
                key={kind}
                variant="secondary"
                disabled={action.isPending || reason.trim().length < 3}
                onClick={() => action.mutate(kind)}
              >
                {t(`improvements.${kind}`)}
              </Button>
            ))}
            <Button variant="secondary" onClick={() => setShowQuote((v) => !v)}>
              {t('improvements.estimate')}
            </Button>
            <Button
              variant="secondary"
              disabled={action.isPending || proposal.state === 'rejected'}
              onClick={() => action.mutate('rebase')}
            >
              {t('improvements.rebase')}
            </Button>
          </div>
          {showQuote && (
            <section>
              <label>
                {t('improvements.budget')}
                <input
                  type="number"
                  min="0.01"
                  max="250"
                  step="0.01"
                  value={usd}
                  onChange={(e) => setUsd(e.target.value)}
                />
              </label>
              <label>
                {t('improvements.scan')}
                <input
                  type="number"
                  min="1"
                  max="100"
                  value={scan}
                  onChange={(e) => setScan(e.target.value)}
                />
              </label>
              {quote.data && (
                <>
                  <p>
                    {t('improvements.coverage', {
                      count: Object.keys(quote.data.required_cases).length,
                    })}
                  </p>
                  {quote.data.blockers.map((b) => (
                    <p key={b}>
                      {t(`improvements.blockers.${b}`, {
                        defaultValue: t('improvements.needsReview'),
                      })}
                    </p>
                  ))}
                  {quote.data.warnings.map((b) => (
                    <p key={b}>
                      {t(`improvements.blockers.${b}`, {
                        defaultValue: t('improvements.needsReview'),
                      })}
                    </p>
                  ))}
                  {quote.data.blockers.includes('data_snapshot_unfixed') && (
                    <label>
                      <input
                        type="checkbox"
                        checked={liveComparison}
                        onChange={(e) => setLiveComparison(e.target.checked)}
                      />
                      {t('improvements.liveComparison')}
                    </label>
                  )}
                  <Button
                    disabled={
                      action.isPending ||
                      quote.isFetching ||
                      quote.data.blockers.some(
                        (b) => b !== 'data_snapshot_unfixed' || !liveComparison,
                      )
                    }
                    onClick={() => action.mutate('verify')}
                  >
                    {t('improvements.verify')}
                  </Button>
                </>
              )}
            </section>
          )}
          {status.data?.warnings.includes('project_term_scope') && (
            <label>
              <input
                type="checkbox"
                checked={projectScope}
                onChange={(e) => setProjectScope(e.target.checked)}
              />
              {t('improvements.confirmScope')}
            </label>
          )}
          {status.data && (
            <Button
              disabled={
                action.isPending ||
                blockers.length > 0 ||
                (status.data.warnings.includes('project_term_scope') && !projectScope)
              }
              onClick={() => action.mutate('apply')}
            >
              {t('improvements.apply')}
            </Button>
          )}
        </>
      )}
      {(action.error || quote.error || status.error || evidence.error || history.error) && (
        <p role="alert" className="form-error">
          {
            (action.error || quote.error || status.error || evidence.error || history.error)
              ?.message
          }
        </p>
      )}
    </article>
  );
}

function ChangeText({ changes }: { changes: ImprovementProposal['changes'] }) {
  const { t } = useTranslation('evaluation');
  return (
    <ul className="proposal-changes">
      {changes.map((c, i) => (
        <li key={i}>
          {c.kind === 'term.add'
            ? `${c.term.term}: ${c.term.meaning}`
            : c.kind === 'term.update'
              ? `${c.term}: ${c.meaning ?? ''}`
              : c.kind === 'concept.add'
                ? `${c.label}: ${c.description ?? ''}`
                : t('improvements.needsReview')}
        </li>
      ))}
    </ul>
  );
}
