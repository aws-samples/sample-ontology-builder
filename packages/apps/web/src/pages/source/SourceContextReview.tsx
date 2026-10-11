import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Check, FileText } from 'lucide-react';
import { useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import { panelId, TabList, tabId } from '../../components/Tabs';
import { keys } from '../../lib/query-keys';
import {
  collectionName,
  contextApi,
  contextWorking,
  inPreparation,
  type BindingStatus,
  type ContextChoice,
  type ContextReview,
  type ContextReviewInput,
} from '../../lib/source-context';
import { ContextPreparation } from './ContextPreparation';
import { ContextTerms, type EditableTerm } from './ContextTerms';
import './source-context.css';

const TABS = ['datasets', 'fields', 'terms'] as const;
const STATUSES: BindingStatus[] = ['exact', 'structural', 'ambiguous', 'conflict', 'unavailable'];
type Patch = Omit<ContextReviewInput, 'version'>;

function Fields({
  projectId,
  view,
  shown,
  disabled,
  save,
}: {
  projectId: string;
  view: ContextReview;
  shown: boolean;
  disabled: boolean;
  save: (body: Patch) => void;
}) {
  const { t } = useTranslation('sourceContext');
  const [status, setStatus] = useState<BindingStatus>();
  const [search, setSearch] = useState('');
  const [start, setStart] = useState(0);
  const { draft } = view;
  const fields = useQuery({
    queryKey: keys.contextBindings(projectId, draft.id, draft.version, start, status, search),
    queryFn: () => contextApi.bindings(projectId, draft.id, draft.version, start, status, search),
    enabled: shown,
    refetchOnWindowFocus: false,
  });
  return (
    <div className="context-fields">
      <div className="context-toolbar">
        <input
          type="search"
          value={search}
          aria-label={t('fieldSearch')}
          placeholder={t('fieldSearch')}
          onChange={(event) => {
            setSearch(event.target.value);
            setStart(0);
          }}
        />
        <select
          aria-label={t('tabs.fields')}
          value={status ?? ''}
          onChange={(event) => {
            setStatus((event.target.value || undefined) as BindingStatus | undefined);
            setStart(0);
          }}
        >
          <option value="">{t('all')}</option>
          {STATUSES.map((state) => (
            <option value={state} key={state}>
              {t(`binding.${state}`)} · {view.counts?.[state] ?? 0}
            </option>
          ))}
        </select>
      </div>
      <div className="context-inline-actions">
        <span>{t('accepted', { count: view.accepted ?? 0 })}</span>
        <Button
          variant="secondary"
          disabled={disabled}
          onClick={() => save({ accept_exact: true })}
        >
          <Check size={14} aria-hidden="true" />
          {t('acceptExact')}
        </Button>
      </div>
      <ul className="context-bindings">
        {fields.data?.bindings.map((binding) => (
          <li key={binding.id} data-status={binding.status}>
            <div className="context-binding-top">
              <label>
                <input
                  type="checkbox"
                  aria-label={`${binding.claim.description || binding.claim.path.join('.')} · ${t('selectDescription')}`}
                  checked={binding.accepted ?? false}
                  disabled={disabled || !['exact', 'structural'].includes(binding.status)}
                  onChange={(event) =>
                    save(
                      event.target.checked
                        ? { accept_add: [binding.id] }
                        : { accept_remove: [binding.id] },
                    )
                  }
                />
                <code>
                  {binding.claim.path
                    .map((part) => part.replace(/^k:/, ''))
                    .join('.')
                    .replaceAll('.[]', '[]') || binding.collection.name}
                </code>
              </label>
              <span className="context-binding-status">{t(`binding.${binding.status}`)}</span>
            </div>
            <p>{binding.claim.description}</p>
            <div className="context-binding-targets">
              {binding.targets.map((target, i) => (
                <code key={i}>
                  {target.table}
                  {target.column ? `.${target.column}` : ''}
                </code>
              ))}
              {!binding.targets.length && <span>{collectionName(binding.collection)}</span>}
            </div>
            {!!binding.reason && <p className="field-hint">{binding.reason}</p>}
            {!!binding.conflicts?.length && !binding.resolved && (
              <Button
                variant="ghost"
                disabled={disabled}
                onClick={() => save({ resolved: [binding.id] })}
              >
                {t('selectConflicting')}
              </Button>
            )}
            <details className="context-citation">
              <summary>
                {t('evidence')}
                {binding.claim.citation.sheet &&
                  ` · ${binding.claim.citation.sheet} · ${binding.claim.citation.cell}`}
              </summary>
              <blockquote>{binding.claim.citation.quote}</blockquote>
            </details>
          </li>
        ))}
      </ul>
      {fields.isPending && <p role="status">{t('loading')}</p>}
      {fields.isError && (
        <p className="form-error" role="alert">
          {fields.error.message}
        </p>
      )}
      {fields.data?.total === 0 && <p className="field-hint">{t('noBindings')}</p>}
      {!!fields.data?.total && (
        <div className="context-pager">
          <Button
            variant="ghost"
            disabled={!start || fields.isFetching}
            onClick={() => setStart(Math.max(0, start - 100))}
          >
            {t('previous')}
          </Button>
          <span>
            {t('page', {
              start: start + 1,
              end: start + fields.data.bindings.length,
              total: fields.data.total,
            })}
          </span>
          <Button
            variant="ghost"
            disabled={fields.data.next == null || fields.isFetching}
            onClick={() => setStart(fields.data!.next!)}
          >
            {t('next')}
          </Button>
        </div>
      )}
    </div>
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
  const [tab, setTab] = useState<(typeof TABS)[number]>('datasets');
  const [search, setSearch] = useState('');
  const [choices, setChoices] = useState<ContextChoice[] | null>(null);
  const [terms, setTerms] = useState<EditableTerm[] | null>(null);
  const { draft } = view;
  const collections = view.collections ?? [];
  const datasets = view.datasets ?? [];
  const selected =
    choices ??
    datasets.map((data) => ({
      dataset: data.id,
      collection: data.collection_id ?? null,
      service: data.origin?.service ?? '',
      region: data.origin?.region ?? '',
    }));
  const termRows =
    terms ?? (view.terms ?? []).map((value, index) => ({ id: `${index}:${value.term}`, value }));
  const change = useMutation({
    mutationFn: (body: Patch) =>
      contextApi.review(projectId, draft.id, { ...body, version: draft.version }),
    onSuccess: update,
  });
  const action = useMutation({
    mutationFn: (kind: 'confirm' | 'analyze' | 'rebind' | 'retry') =>
      contextApi[kind](projectId, draft.id, draft.version),
    onSuccess: update,
  });
  const editing = writable && draft.phase === 'review';
  const pending = change.isPending || action.isPending;
  const disabled = !editing || pending;
  const dirty = choices !== null || terms !== null;
  const missing = collections.filter(
    (collection) => !datasets.some((data) => data.collection_id === collection.id),
  );
  const failed = view.analysis?.status === 'failed';
  const succeeded = view.analysis?.status === 'succeeded';

  function select(dataset: string, patch: Partial<ContextChoice>) {
    setChoices(selected.map((item) => (item.dataset === dataset ? { ...item, ...patch } : item)));
  }
  function resetAndReload() {
    setChoices(null);
    setTerms(null);
    change.reset();
    action.reset();
    reload();
  }

  return (
    <>
      <div className="context-review-body">
        <p className="context-review-intro">{t('reviewHint')}</p>
        {draft.base_version != null && <p className="field-hint">{t('changedHint')}</p>}
        <div className="context-materials">
          {draft.material_refs.map((material) => (
            <span className="context-material" key={material.document_id}>
              <FileText size={14} aria-hidden="true" />
              {material.name}
            </span>
          ))}
        </div>
        {!!datasets.length && (
          <p className="context-counts">
            <span>{t('datasets', { count: datasets.length })}</span>
            <span>{t('tables', { count: new Set(datasets.flatMap((d) => d.tables)).size })}</span>
            <span>{t('collections', { count: collections.length })}</span>
          </p>
        )}
        {contextWorking(view) && (
          <p className="context-job" role="status">
            {t(`phase.${draft.phase}`)}
          </p>
        )}
        {succeeded && (
          <p className="context-job" role="status">
            <strong>
              {t(
                view.analysis?.candidate || view.analysis?.held_candidate
                  ? 'candidate'
                  : 'appliedVersion',
                { version: view.analysis?.knowledge_version ?? '…' },
              )}
            </strong>
            {(view.analysis?.candidate || view.analysis?.held_candidate) && (
              <span>{t('candidateHint')}</span>
            )}
          </p>
        )}
        {(draft.error || view.analysis?.error) && (
          <p role="alert" className="form-error">
            {draft.error || view.analysis?.error}
          </p>
        )}
        {!!view.warnings?.length && (
          <details className="context-citation">
            <summary>{t('evidence')}</summary>
            <ul>
              {view.warnings.map((warning, index) => (
                <li key={index}>{warning}</li>
              ))}
            </ul>
          </details>
        )}
        {!!datasets.length && (
          <>
            <TabList
              className="context-tabs"
              label={t('review')}
              idBase={tabsId}
              tabs={[...TABS]}
              value={tab}
              onChange={setTab}
              render={(value) => t(`tabs.${value}`)}
            />
            <div
              role="tabpanel"
              id={panelId(tabsId, 'datasets')}
              aria-labelledby={tabId(tabsId, 'datasets')}
              hidden={tab !== 'datasets'}
            >
              <p className="field-hint">{t('mappingHint')}</p>
              <input
                type="search"
                aria-label={t('datasetSearch')}
                placeholder={t('datasetSearch')}
                value={search}
                onChange={(event) => setSearch(event.target.value)}
              />
              <div className="context-dataset-list">
                {datasets
                  .filter((data) =>
                    `${data.file_name} ${data.root_table} ${data.origin?.relative_path}`
                      .toLowerCase()
                      .includes(search.toLowerCase()),
                  )
                  .map((data) => {
                    const value = selected.find((choice) => choice.dataset === data.id)!;
                    const suggested = data.suggested_collections ?? [];
                    const ordered = [...collections].sort(
                      (a, b) => Number(suggested.includes(b.id)) - Number(suggested.includes(a.id)),
                    );
                    return (
                      <div className="context-dataset" key={data.id}>
                        <div>
                          <strong title={data.file_name}>{data.file_name}</strong>
                          <code>{data.root_table}</code>
                          {!!data.origin?.relative_path && (
                            <small>{data.origin.relative_path}</small>
                          )}
                          <small>{t('tables', { count: data.tables.length })}</small>
                        </div>
                        <label className="field">
                          {t('collection')}
                          <select
                            value={value.collection ?? ''}
                            disabled={disabled}
                            onChange={(event) => {
                              const chosen = collections.find((c) => c.id === event.target.value);
                              select(data.id, {
                                collection: event.target.value || null,
                                service: chosen?.service || chosen?.group || '',
                              });
                            }}
                          >
                            <option value="">{t('notMapped')}</option>
                            {ordered.map((collection) => (
                              <option key={collection.id} value={collection.id}>
                                {suggested.includes(collection.id) ? `${t('suggested')} · ` : ''}
                                {collectionName(collection)}
                              </option>
                            ))}
                          </select>
                        </label>
                        <label className="field">
                          {t('region')}
                          <input
                            value={value.region ?? ''}
                            maxLength={120}
                            disabled={disabled}
                            onChange={(event) => select(data.id, { region: event.target.value })}
                          />
                        </label>
                      </div>
                    );
                  })}
              </div>
              {editing && (
                <Button
                  variant="secondary"
                  disabled={!choices || pending}
                  onClick={() =>
                    change.mutate({ choices: selected }, { onSuccess: () => setChoices(null) })
                  }
                >
                  {t('saveMappings')}
                </Button>
              )}
              {!!missing.length && (
                <details className="context-missing">
                  <summary>
                    {t('missingCollections')} · {missing.length}
                  </summary>
                  <p className="field-hint">{t('missingHint')}</p>
                  <ul>
                    {missing.map((collection) => (
                      <li key={collection.id}>{collectionName(collection)}</li>
                    ))}
                  </ul>
                </details>
              )}
            </div>
            <div
              role="tabpanel"
              id={panelId(tabsId, 'fields')}
              aria-labelledby={tabId(tabsId, 'fields')}
              hidden={tab !== 'fields'}
            >
              <Fields
                projectId={projectId}
                view={view}
                shown={tab === 'fields'}
                disabled={disabled}
                save={(body) => change.mutate(body)}
              />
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
                collections={collections}
                rows={termRows}
                onChange={setTerms}
                dirty={terms !== null}
                disabled={disabled}
                onSave={() =>
                  change.mutate(
                    {
                      terms: termRows.map(({ value }) => ({
                        ...value,
                        synonyms: (value.synonyms ?? []).map((v) => v.trim()).filter(Boolean),
                      })),
                    },
                    { onSuccess: () => setTerms(null) },
                  )
                }
              />
            </div>
          </>
        )}
        {[change.error, action.error].filter(Boolean).map((error, i) => (
          <p role="alert" className="form-error" key={i}>
            {error!.message}
          </p>
        ))}
        {(change.isError || action.isError) && (
          <Button variant="ghost" onClick={resetAndReload}>
            {t('reload')}
          </Button>
        )}
      </div>
      <footer className="context-review-footer">
        <span className="field-hint">
          {dirty ? t('saveFirst') : t('accepted', { count: view.accepted ?? 0 })}
        </span>
        <div>
          {editing && (
            <Button
              variant="ghost"
              disabled={pending || dirty}
              onClick={() => action.mutate('rebind')}
            >
              {t('rebind')}
            </Button>
          )}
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
              disabled={pending || dirty || (!view.accepted && !view.terms?.length)}
              onClick={() => action.mutate('confirm')}
            >
              {t('confirm')}
            </Button>
          )}
          {writable &&
            draft.confirmed_revision &&
            !succeeded &&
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
  const query = useQuery({
    queryKey: keys.contextDraft(projectId, draftId),
    queryFn: () => contextApi.get(projectId, draftId),
    refetchInterval: (read) => (contextWorking(read.state.data) ? 2500 : false),
    refetchOnWindowFocus: false,
  });
  function update(view: ContextReview) {
    cache.setQueryData(keys.contextDraft(projectId, draftId), view);
    void cache.invalidateQueries({ queryKey: keys.sources(projectId) });
    void cache.invalidateQueries({ queryKey: keys.knowledge.all(projectId) });
  }
  return (
    <Dialog open title={t('review')} onClose={onClose} wide className="source-context-dialog">
      {query.isPending && <p role="status">{t('loading')}</p>}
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
