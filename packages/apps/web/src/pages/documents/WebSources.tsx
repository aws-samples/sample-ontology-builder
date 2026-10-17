import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Globe, LoaderCircle } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import { LoadError, isAbsent } from '../../components/LoadError';
import { collectionKeys } from '../../lib/document-collections';
import {
  DEFAULT_CAPS,
  chosenPages,
  webApi,
  webKeys,
  webWorking,
  type WebCaps,
  type WebPreview,
  type WebSource,
  type WebView,
} from '../../lib/web-sources';
import './web-sources.css';
import { DocumentLoading } from './DocumentLoading';
import { WebSummary } from './WebSummary';

/**
 * Web sites added as document sources: a start URL, its preview (sections with their
 * pages and last changes, the estimate), the sections chosen with caps, then its crawl in
 * the worker. Once imported it is a collection of the list below, its progress the
 * collection's own.
 */
export function WebSources({ projectId, canEdit }: { projectId: string; canEdit: boolean }) {
  const { t } = useTranslation('documents');
  const [opened, setOpened] = useState<string | 'new'>();
  const list = useQuery({
    queryKey: webKeys.all(projectId),
    queryFn: () => webApi.list(projectId),
    refetchInterval: (q) => (q.state.data?.sources?.some(webWorking) ? 3000 : false),
  });
  if (list.isError && isAbsent(list.error)) return null;
  const shown = list.data?.sources ?? [];
  return (
    <div className="web-sources">
      {canEdit && (
        <Button variant="secondary" onClick={() => setOpened('new')}>
          <Globe size={14} />
          {t('web.add')}
        </Button>
      )}
      {!!shown.length && (
        <ul aria-label={t('web.title')}>
          {shown.map((s) => (
            <li key={s.id}>
              <button type="button" className="collection-row" onClick={() => setOpened(s.id)}>
                <Globe size={18} />
                <span>
                  <strong>{s.start_url}</strong>
                  <small>
                    {t(`web.phase.${s.phase}`)}
                    {s.phase === 'crawling' &&
                      ` · ${t('web.progress', { fetched: s.fetched, known: s.known })}`}
                  </small>
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
      <Dialog
        open={!!opened}
        title={t('web.title')}
        onClose={() => setOpened(undefined)}
        className="web-source-dialog"
      >
        {opened && (
          <WebSourceSteps
            key={opened}
            projectId={projectId}
            sourceId={opened === 'new' ? undefined : opened}
            canEdit={canEdit}
            onCreated={setOpened}
          />
        )}
      </Dialog>
    </div>
  );
}

export function WebSourceSteps({
  projectId,
  sourceId,
  canEdit,
  onCreated,
  onReview,
}: {
  projectId: string;
  sourceId?: string;
  canEdit: boolean;
  onCreated: (id: string) => void;
  onReview?: () => void;
}) {
  const { t } = useTranslation('documents');
  const cache = useQueryClient();
  const [url, setUrl] = useState('');
  const create = useMutation({
    mutationFn: () => webApi.create(projectId, url.trim()),
    onSuccess: ({ source }) => {
      void cache.invalidateQueries({ queryKey: webKeys.all(projectId) });
      onCreated(source.id);
    },
  });
  const view = useQuery<WebView>({
    queryKey: webKeys.one(projectId, sourceId ?? ''),
    queryFn: ({ signal }) => webApi.read(projectId, sourceId!, signal),
    placeholderData: () => {
      const source = cache
        .getQueryData<{ sources: WebSource[] }>(webKeys.all(projectId))
        ?.sources.find((item) => item.id === sourceId);
      return source && ['imported', 'summarizing'].includes(source.phase)
        ? { source, preview: null, report: null }
        : undefined;
    },
    enabled: !!sourceId,
    refetchInterval: (q) => (webWorking(q.state.data?.source) ? 2000 : false),
  });
  if (!sourceId) {
    return (
      <div className="collection-upload">
        <p>{t('web.urlHint')}</p>
        <label className="field">
          <span>{t('web.url')}</span>
          <input
            type="url"
            value={url}
            placeholder="https://docs.example.com/"
            disabled={create.isPending}
            onChange={(event) => setUrl(event.target.value)}
          />
        </label>
        {create.isError && <LoadError error={create.error} />}
        <div className="edit-actions">
          <Button disabled={!url.trim() || create.isPending} onClick={() => create.mutate()}>
            {t('web.find')}
          </Button>
        </div>
      </div>
    );
  }
  if (view.isError) return <LoadError error={view.error} onRetry={() => void view.refetch()} />;
  const source = view.data?.source;
  if (!source) return <DocumentLoading label={t('list.loading')} />;
  const refresh = () => {
    void cache.invalidateQueries({ queryKey: webKeys.one(projectId, source.id) });
    void cache.invalidateQueries({ queryKey: webKeys.all(projectId) });
    void cache.invalidateQueries({ queryKey: collectionKeys.all(projectId) });
  };
  const imported = source.phase === 'imported' || source.phase === 'summarizing';
  return (
    <div className={`web-source-steps${imported ? ' web-source-imported' : ''}`}>
      {!imported && <p className="web-source-url">{source.start_url}</p>}
      {!imported && (
        <p role="status">
          {webWorking(source) && <LoaderCircle className="spin" size={14} />}
          {t(`web.phase.${source.phase}`)}
          {source.phase === 'crawling' &&
            ` · ${t('web.progress', { fetched: source.fetched, known: source.known })}`}
        </p>
      )}
      {source.phase === 'failed' && source.error && (
        <p className="form-error">{t('web.failed', { error: source.error })}</p>
      )}
      {imported && (
        <Imported
          projectId={projectId}
          source={source}
          canEdit={canEdit}
          onDone={refresh}
          onReview={onReview}
        />
      )}
      {source.phase === 'over_cap' && (
        <RaiseCaps projectId={projectId} source={source} canEdit={canEdit} onDone={refresh} />
      )}
      {view.data?.preview && ['previewed', 'failed'].includes(source.phase) && (
        <ChooseSections
          projectId={projectId}
          source={source}
          preview={view.data.preview}
          canEdit={canEdit}
          onStarted={refresh}
        />
      )}
    </div>
  );
}

function Imported({
  projectId,
  source,
  canEdit,
  onDone,
  onReview,
}: {
  projectId: string;
  source: WebSource;
  canEdit: boolean;
  onDone: () => void;
  onReview?: () => void;
}) {
  const { t } = useTranslation('documents');
  const summarize = useMutation({
    mutationFn: () => webApi.askSummary(projectId, source),
    onSuccess: onDone,
  });
  const again = useMutation({
    mutationFn: () => webApi.refresh(projectId, source),
    onSuccess: onDone,
  });
  return (
    <div className="web-imported">
      <header className="web-imported-header">
        <div>
          <h2>{t('web.summary')}</h2>
          <p>{t('web.summaryHint')}</p>
        </div>
        {onReview && <Button onClick={onReview}>{t('library.review')}</Button>}
        {canEdit && (
          <div className="edit-actions">
            <Button
              variant="secondary"
              disabled={again.isPending || source.phase === 'summarizing'}
              onClick={() => again.mutate()}
            >
              {t('web.refresh')}
            </Button>
            <Button
              variant="secondary"
              disabled={summarize.isPending || source.phase === 'summarizing'}
              onClick={() => summarize.mutate()}
            >
              {source.phase === 'summarizing' ? t('web.phase.summarizing') : t('web.summarize')}
            </Button>
          </div>
        )}
        {source.refresh && (
          <details className="web-import-info">
            <summary>{t('web.importInfo')}</summary>
            <p>{t('web.refreshed', { unchanged: source.unchanged, fresh: source.new_pages })}</p>
          </details>
        )}
      </header>
      {source.error && <p className="form-error">{t('web.failed', { error: source.error })}</p>}
      {canEdit && (
        <>
          {again.isError && <LoadError error={again.error} />}
          {summarize.isError && <LoadError error={summarize.error} />}
        </>
      )}
      {!!source.summary_key && <WebSummary projectId={projectId} source={source} />}
      {!source.summary_key &&
        (source.phase === 'summarizing' ? (
          <DocumentLoading label={t('web.phase.summarizing')} />
        ) : (
          <div className="web-summary-empty">{t('web.summaryNotWritten')}</div>
        ))}
    </div>
  );
}

function CapsFields({ caps, onChange }: { caps: WebCaps; onChange: (caps: WebCaps) => void }) {
  const { t } = useTranslation('documents');
  const field = (key: keyof WebCaps, label: string, step: number) => (
    <label className="field">
      <span>{label}</span>
      <input
        type="number"
        min={step}
        step={step}
        value={caps[key]}
        onChange={(event) => onChange({ ...caps, [key]: Number(event.target.value) })}
      />
    </label>
  );
  return (
    <fieldset className="web-caps">
      <legend>{t('web.caps')}</legend>
      {field('pages', t('web.capPages'), 1)}
      {field('tokens', t('web.capTokens'), 1000)}
      {field('usd', t('web.capUsd'), 1)}
    </fieldset>
  );
}

function ChooseSections({
  projectId,
  source,
  preview,
  canEdit,
  onStarted,
}: {
  projectId: string;
  source: WebSource;
  preview: WebPreview;
  canEdit: boolean;
  onStarted: () => void;
}) {
  const { t } = useTranslation('documents');
  const [chosen, setChosen] = useState<string[]>(source.sections);
  const [caps, setCaps] = useState<WebCaps>(source.caps ?? DEFAULT_CAPS);
  const [confirmed, setConfirmed] = useState(false);
  const start = useMutation({
    mutationFn: () => webApi.start(projectId, source, chosen, caps),
    onSuccess: onStarted,
  });
  const pages = chosenPages(preview, chosen);
  const share = preview.sections.pages ? pages / preview.sections.pages : 0;
  const estimate = preview.estimate;
  const toggle = (name: string) =>
    setChosen((was) => (was.includes(name) ? was.filter((n) => n !== name) : [...was, name]));
  return (
    <div className="web-sections">
      <p>
        {t('web.found', {
          pages: preview.sections.pages,
          sitemaps: preview.sitemaps.length,
          blocked: source.robots_blocked,
        })}
      </p>
      <fieldset>
        <legend>{t('web.sections')}</legend>
        <ul>
          {preview.sections.children.map((s) => (
            <li key={s.name}>
              <label>
                <input
                  type="checkbox"
                  checked={chosen.includes(s.name)}
                  disabled={!canEdit}
                  onChange={() => toggle(s.name)}
                />
                <strong>{s.name}</strong>
                <small>
                  {t('web.pages', { count: s.pages })}
                  {s.lastmod &&
                    ` · ${t('web.lastmod', { first: s.lastmod[0], last: s.lastmod[1] })}`}
                </small>
              </label>
              {!!s.children.length && (
                <details>
                  <summary>{t('web.subsections', { count: s.children.length })}</summary>
                  <ul>
                    {s.children.map((c) => (
                      <li key={c.name}>
                        {c.name} <small>{t('web.pages', { count: c.pages })}</small>
                      </li>
                    ))}
                  </ul>
                </details>
              )}
            </li>
          ))}
        </ul>
        <small className="field-hint">{t('web.allWhenNone')}</small>
      </fieldset>
      <p className="web-estimate">
        {t('web.estimate', {
          pages,
          tokens: Math.round(estimate.tokens * share).toLocaleString(),
          minutes: Math.ceil(estimate.fetch_minutes * share),
          dollars: (estimate.upper_bound_all_sonnet_full.dollars * share).toFixed(0),
        })}
      </p>
      <p className="field-hint">{t('web.estimateHint')}</p>
      <CapsFields caps={caps} onChange={setCaps} />
      {canEdit && (
        <>
          <label className="web-confirm">
            <input
              type="checkbox"
              checked={confirmed}
              onChange={(event) => setConfirmed(event.target.checked)}
            />
            {t('web.confirm')}
          </label>
          {start.isError && <LoadError error={start.error} />}
          <div className="edit-actions">
            <Button disabled={!confirmed || start.isPending} onClick={() => start.mutate()}>
              {t('web.start')}
            </Button>
          </div>
        </>
      )}
    </div>
  );
}

function RaiseCaps({
  projectId,
  source,
  canEdit,
  onDone,
}: {
  projectId: string;
  source: WebSource;
  canEdit: boolean;
  onDone: () => void;
}) {
  const { t } = useTranslation('documents');
  const [caps, setCaps] = useState<WebCaps>(source.caps);
  const raise = useMutation({
    mutationFn: () => webApi.raiseCaps(projectId, source, caps),
    onSuccess: onDone,
  });
  return (
    <div className="web-over-cap">
      <p>
        {t('web.overCap', {
          reason: source.error,
          usd: source.measured_usd.toFixed(2),
          tokens: source.measured_tokens.toLocaleString(),
        })}
      </p>
      {canEdit && (
        <>
          <CapsFields caps={caps} onChange={setCaps} />
          {raise.isError && <LoadError error={raise.error} />}
          <div className="edit-actions">
            <Button disabled={raise.isPending} onClick={() => raise.mutate()}>
              {t('web.raise')}
            </Button>
          </div>
        </>
      )}
    </div>
  );
}
