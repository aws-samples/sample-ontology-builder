import { KnowledgeLoader } from '../../components/KnowledgeLoader';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Check, FileText, RefreshCw, Sparkles } from 'lucide-react';
import { useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import { panelId, TabList, tabId } from '../../components/Tabs';
import { jobError } from '../../lib/jobs';
import { keys } from '../../lib/query-keys';
import {
  contextApi,
  contextWorking,
  datasetGroups,
  inPreparation,
  termNeedsPerson,
  useContextDraft,
  type ContextReview,
  type ContextReviewInput,
  type ContextTerm,
} from '../../lib/source-context';
import { CandidateReviewLink, useCandidateStatus } from './CandidateReview';
import { ContextDatasets } from './ContextDatasets';
import { ContextFields } from './ContextFields';
import { ContextPreparation } from './ContextPreparation';
import { ContextTerms, type EditableTerm } from './ContextTerms';
import './source-context.css';
import '../../components/popup-scroll.css';

const TABS = ['datasets', 'fields', 'terms'] as const;
type Tab = (typeof TABS)[number];
type Patch = Omit<ContextReviewInput, 'version'>;

const cleaned = (rows: EditableTerm[]): ContextTerm[] =>
  rows.map(({ value }) => ({
    ...value,
    synonyms: (value.synonyms ?? []).map((v) => v.trim()).filter(Boolean),
  }));

/** The three big numbers and what happens next, read at a glance. */
function Summary({
  view,
  open,
  editing,
  pending,
  rebind,
}: {
  view: ContextReview;
  open: number;
  editing: boolean;
  pending: boolean;
  rebind: () => void;
}) {
  const { t } = useTranslation('sourceContext');
  const groups = datasetGroups(view);
  const people = groups.bound.filter((row) => row.match?.basis === 'person').length;
  const stats = [
    { key: 'auto', count: groups.bound.length - people, tone: 'success' },
    {
      key: 'open',
      count: groups.open.length,
      tone: editing && groups.open.length ? 'warning' : 'muted',
    },
    { key: 'unbound', count: groups.unbound.length, tone: 'muted' },
  ] as const;
  const working = contextWorking(view);
  return (
    <section className="context-summary" aria-label={t('summary.label')}>
      <div className="context-summary-text">
        <Sparkles size={16} aria-hidden="true" />
        <p>
          {!editing && view.draft.confirmed_revision
            ? t('summary.applied')
            : !view.matched
              ? t('summary.legacy')
              : open
                ? t('summary.ready', { count: view.datasets.length })
                : t('summary.clear', { count: view.datasets.length })}
        </p>
      </div>
      {working && (
        <p className="context-job" role="status">
          <span className="context-prep-dot" aria-hidden="true" />
          {t(`phase.${view.draft.phase}`)}
        </p>
      )}
      {view.matched && (
        <dl className="context-stats">
          {stats.map((stat) => (
            <div className="context-stat" data-tone={stat.tone} key={stat.key}>
              <dt>{t(`summary.${stat.key}`)}</dt>
              <dd>
                {stat.count}
                {stat.key === 'auto' && !!people && (
                  <small>{t('summary.byPerson', { count: people })}</small>
                )}
              </dd>
            </div>
          ))}
        </dl>
      )}
      <div className="context-summary-foot">
        <span className="context-materials">
          {view.draft.material_refs.map((material) => (
            <span className="context-material" key={material.document_id} title={material.name}>
              <FileText size={13} aria-hidden="true" />
              {material.name}
            </span>
          ))}
        </span>
        {editing && (
          <Button
            variant={view.matched ? 'ghost' : 'primary'}
            className="context-rebind"
            disabled={pending}
            onClick={rebind}
          >
            <RefreshCw size={13} aria-hidden="true" />
            {t(view.matched ? 'rebind' : 'summary.bindAgain')}
          </Button>
        )}
      </div>
    </section>
  );
}

/**
 * What the analysis made: the version it applied, or a candidate, with the way to its
 * review. A candidate is said as it is now: applied or discarded since, it is no longer
 * one to review.
 */
function AnalysisOutcome({
  projectId,
  version,
  candidate,
}: {
  projectId: string;
  version: number | null;
  candidate: boolean;
}) {
  const { t } = useTranslation('sourceContext');
  const status = useCandidateStatus(projectId, version, candidate);
  if (!candidate || status === 'published') {
    return (
      <p className="context-job" role="status">
        <strong>{t('appliedVersion', { version: version ?? '…' })}</strong>
      </p>
    );
  }
  if (status === 'discarded') {
    return (
      <p className="context-job" role="status">
        <strong>{t('candidateDiscarded', { version: version ?? '…' })}</strong>
      </p>
    );
  }
  return (
    <p className="context-job" role="status">
      <strong>{t('candidate', { version: version ?? '…' })}</strong>
      <span>{t('candidateHint')}</span>
      {version !== null && <CandidateReviewLink version={version} />}
    </p>
  );
}

function ReviewContents({
  projectId,
  view,
  writable,
  update,
  reload,
  onClose,
}: {
  projectId: string;
  view: ContextReview;
  writable: boolean;
  update: (view: ContextReview) => void;
  reload: () => void;
  onClose: () => void;
}) {
  const { t } = useTranslation('sourceContext');
  const tabsId = useId();
  const [tab, setTab] = useState<Tab>('datasets');
  const [terms, setTerms] = useState<EditableTerm[] | null>(null);
  const { draft } = view;
  const termRows =
    terms ?? view.terms.map((value, index) => ({ id: `${index}:${value.term}`, value }));
  const change = useMutation({
    mutationFn: (body: Patch) =>
      contextApi.review(projectId, draft.id, { ...body, version: draft.version }),
    onSuccess: update,
  });
  const action = useMutation({
    mutationFn: (kind: 'analyze' | 'rebind' | 'retry') =>
      contextApi[kind](projectId, draft.id, draft.version),
    onSuccess: update,
  });
  // Applying is one step for the person: terms still being edited are kept first, then
  // the review is confirmed and analysed with what it says.
  const apply = useMutation({
    mutationFn: async () => {
      let current = view;
      if (terms !== null)
        current = await contextApi.review(projectId, draft.id, {
          terms: cleaned(terms),
          version: current.draft.version,
        });
      const confirmed = await contextApi.confirm(projectId, draft.id, current.draft.version);
      update(confirmed);
      setTerms(null);
      return contextApi.analyze(projectId, draft.id, confirmed.draft.version);
    },
    onSuccess: update,
  });
  const editing = writable && draft.phase === 'review';
  const pending = change.isPending || action.isPending || apply.isPending;
  const disabled = !editing || pending;
  const groups = datasetGroups(view);
  const openTerms = termRows.filter((row) => termNeedsPerson(view, row.value)).length;
  const open = { datasets: groups.open.length, fields: view.open_conflicts, terms: openTerms };
  const openTotal = open.datasets + open.fields + open.terms;
  const failed = view.analysis?.status === 'failed';
  const succeeded = view.analysis?.status === 'succeeded';
  const errors = [change.error, action.error, apply.error].filter(Boolean);

  function resetAndReload() {
    setTerms(null);
    change.reset();
    action.reset();
    apply.reset();
    reload();
  }

  return (
    <>
      <div className="context-review-body">
        {!!view.datasets.length && (
          <Summary
            view={view}
            open={openTotal}
            editing={editing}
            pending={pending}
            rebind={() => action.mutate('rebind')}
          />
        )}
        {draft.base_version != null && <p className="field-hint">{t('changedHint')}</p>}
        {contextWorking(view) && !view.datasets.length && (
          <p className="context-job" role="status">
            {t(`phase.${draft.phase}`)}
          </p>
        )}
        {succeeded && (
          <AnalysisOutcome
            projectId={projectId}
            version={view.analysis?.knowledge_version ?? null}
            candidate={Boolean(view.analysis?.candidate || view.analysis?.held_candidate)}
          />
        )}
        {(draft.error || view.analysis?.error) && (
          <p role="alert" className="form-error">
            {jobError(draft.error || view.analysis?.error || '')}
          </p>
        )}
        {!!view.datasets.length && (
          <>
            <TabList
              className="context-tabs"
              label={t('review')}
              idBase={tabsId}
              tabs={[...TABS]}
              value={tab}
              onChange={setTab}
              render={(value) => (
                <>
                  <span>{t(`tabs.${value}`)}</span>
                  {!view.matched ? null : open[value] ? (
                    <span className="context-tab-count">
                      <span aria-hidden="true">{open[value]}</span>
                      <span className="visually-hidden">
                        {t('stepOpen', { count: open[value] })}
                      </span>
                    </span>
                  ) : (
                    <span className="context-tab-done">
                      <Check size={13} aria-hidden="true" />
                      <span className="visually-hidden">{t('stepDone')}</span>
                    </span>
                  )}
                </>
              )}
            />
            <div
              role="tabpanel"
              id={panelId(tabsId, 'datasets')}
              aria-labelledby={tabId(tabsId, 'datasets')}
              hidden={tab !== 'datasets'}
            >
              <ContextDatasets
                view={view}
                disabled={disabled || !view.matched}
                save={(choices) => change.mutate({ choices })}
              />
            </div>
            <div
              role="tabpanel"
              id={panelId(tabsId, 'fields')}
              aria-labelledby={tabId(tabsId, 'fields')}
              hidden={tab !== 'fields'}
            >
              {tab === 'fields' && (
                <ContextFields
                  projectId={projectId}
                  view={view}
                  disabled={disabled}
                  save={(body) => change.mutate(body)}
                />
              )}
            </div>
            <div
              role="tabpanel"
              id={panelId(tabsId, 'terms')}
              aria-labelledby={tabId(tabsId, 'terms')}
              hidden={tab !== 'terms'}
            >
              <ContextTerms
                projectId={projectId}
                draftId={draft.id}
                version={draft.version}
                collections={view.collections}
                rows={termRows}
                needsPerson={(term) => termNeedsPerson(view, term)}
                definitions={view.term_definitions}
                alternatives={view.term_alternatives}
                onChange={setTerms}
                dirty={terms !== null}
                disabled={disabled}
                onSave={() =>
                  change.mutate({ terms: cleaned(termRows) }, { onSuccess: () => setTerms(null) })
                }
              />
            </div>
          </>
        )}
        {!!view.warnings.length && (
          <details className="context-citation">
            <summary>{t('warnings', { count: view.warnings.length })}</summary>
            <ul>
              {view.warnings.map((warning, index) => (
                <li key={index}>{warning}</li>
              ))}
            </ul>
          </details>
        )}
        {errors.map((error, i) => (
          <p role="alert" className="form-error" key={i}>
            {error!.message}
          </p>
        ))}
        {!!errors.length && (
          <Button variant="ghost" onClick={resetAndReload}>
            {t('reload')}
          </Button>
        )}
      </div>
      <footer className="context-review-footer">
        <span
          className="context-footer-note"
          data-open={(editing && (openTotal > 0 || !view.matched)) || undefined}
        >
          {editing
            ? !view.matched
              ? t('footer.legacy')
              : openTotal
                ? t('footer.open', { count: openTotal })
                : t('footer.clear')
            : t('accepted', { count: view.accepted })}
        </span>
        <div>
          {writable && draft.phase === 'stale' && !draft.confirmed_revision && (
            <Button variant="secondary" disabled={pending} onClick={() => action.mutate('retry')}>
              {t('retry')}
            </Button>
          )}
          <Button variant="ghost" onClick={onClose}>
            {t('close')}
          </Button>
          {editing && (
            <Button
              disabled={pending || !view.matched || (!view.accepted && !termRows.length)}
              onClick={() => apply.mutate()}
            >
              {apply.isPending ? t('footer.applying') : t('footer.apply')}
            </Button>
          )}
          {writable &&
            draft.confirmed_revision &&
            !succeeded &&
            !apply.isPending &&
            !contextWorking(view) &&
            (view.analysis?.status !== 'running' ||
              (!!draft.error && view.analysis?.stage === 'queued')) && (
              <Button disabled={pending} onClick={() => action.mutate('analyze')}>
                {t(failed ? 'analyzeAgain' : 'analyze')}
              </Button>
            )}
        </div>
      </footer>
    </>
  );
}

export function SourceContextReviewDialog({
  projectId,
  draftId,
  writable = true,
  onClose,
  onReplace,
}: {
  projectId: string;
  draftId: string;
  writable?: boolean;
  onClose: () => void;
  /** The draft that replaced this one, prepared without the documents that failed. */
  onReplace?: (draftId: string) => void;
}) {
  const { t } = useTranslation('sourceContext');
  const cache = useQueryClient();
  const query = useContextDraft(projectId, draftId, 2500);
  function update(view: ContextReview) {
    cache.setQueryData(keys.contextDraft(projectId, draftId), view);
    void cache.invalidateQueries({ queryKey: keys.sources(projectId) });
    void cache.invalidateQueries({ queryKey: keys.knowledge.all(projectId) });
    if (view.draft.source_id) {
      void cache.invalidateQueries({
        queryKey: keys.sourceContext(projectId, view.draft.source_id),
      });
      void cache.invalidateQueries({ queryKey: keys.analyses(projectId, view.draft.source_id) });
    }
  }
  return (
    <Dialog open title={t('review')} onClose={onClose} wide className="source-context-dialog">
      {query.isPending && (
        <div className="context-review-loading">
          <KnowledgeLoader label={t('loading')} />
        </div>
      )}
      {query.isError && (
        <p role="alert" className="form-error">
          {query.error.message}
        </p>
      )}
      {query.data && inPreparation(query.data) && (
        <>
          <div className="context-review-body">
            <p className="context-review-intro">{t('reviewHint')}</p>
            <ContextPreparation
              projectId={projectId}
              view={query.data}
              writable={writable}
              onReplace={onReplace}
            />
          </div>
          <footer className="context-review-footer">
            <span />
            <div>
              <Button variant="ghost" onClick={onClose}>
                {t('close')}
              </Button>
            </div>
          </footer>
        </>
      )}
      {query.data && !inPreparation(query.data) && (
        <ReviewContents
          projectId={projectId}
          view={query.data}
          writable={writable}
          update={update}
          reload={() => void query.refetch()}
          onClose={onClose}
        />
      )}
    </Dialog>
  );
}
