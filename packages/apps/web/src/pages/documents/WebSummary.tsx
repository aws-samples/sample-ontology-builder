import { BookOpen, ChevronLeft, ChevronRight, ExternalLink, Search } from 'lucide-react';
import { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { ModelMarkdown } from '../../components/ModelMarkdown';
import { webApi, webKeys, type WebSource, type WebSummaryPage } from '../../lib/web-sources';
import { LoadError } from '../../components/LoadError';
import { DocumentLoading } from './DocumentLoading';

const PAGE_SIZE = 6;

export function WebSummary({ projectId, source }: { projectId: string; source: WebSource }) {
  return (
    <SummaryReader
      key={`${projectId}:${source.id}:${source.summary_key}:${source.version}`}
      projectId={projectId}
      source={source}
    />
  );
}

function SummaryReader({ projectId, source }: { projectId: string; source: WebSource }) {
  const { t } = useTranslation('documents');
  const cache = useQueryClient();
  const [selected, setSelected] = useState('');
  const [query, setQuery] = useState('');
  const [page, setPage] = useState(0);
  const key = [
    ...webKeys.one(projectId, source.id),
    'summary-page',
    source.summary_key,
    source.version,
  ];
  const read = useQuery({
    queryKey: [...key, selected, page],
    // Finish this small page into the cache even if the reader switches tabs.
    queryFn: () => webApi.summaryPage(projectId, source.id, selected, page * PAGE_SIZE),
    staleTime: Infinity,
  });
  const sections =
    read.data?.sections ?? cache.getQueryData<WebSummaryPage>([...key, '', 0])?.sections;
  if (!sections)
    return read.isError ? (
      <LoadError error={read.error} onRetry={() => void read.refetch()} />
    ) : (
      <DocumentLoading label={t('web.summaryLoading')} />
    );
  const current = sections.find((section) => section.id === selected) ?? sections[0];
  const title = current.id === '' ? t('web.summaryOverview') : current.name;
  const matches = sections.filter((section) =>
    (section.id === '' ? t('web.summaryOverview') : section.name)
      .toLocaleLowerCase()
      .includes(query.trim().toLocaleLowerCase()),
  );
  const last = Math.max(0, Math.ceil(current.total / PAGE_SIZE) - 1);
  const at = Math.min(page, last);
  const start = at * PAGE_SIZE;
  const end = Math.min(start + PAGE_SIZE, current.total);
  return (
    <div className="web-summary-reader">
      <aside className="web-summary-sidebar" aria-label={t('web.summarySections')}>
        <label className="web-summary-search">
          <Search size={15} aria-hidden="true" />
          <input
            type="search"
            aria-label={t('web.summarySearch')}
            placeholder={t('web.summarySearch')}
            value={query}
            onChange={(event) => setQuery(event.target.value)}
          />
        </label>
        <div className="web-summary-section-label">
          <span>{t('web.summarySections')}</span>
          <span>{sections.length - 1}</span>
        </div>
        <nav className="web-summary-nav" aria-label={t('web.summarySections')}>
          {matches.map((section) => (
            <button
              key={section.id}
              type="button"
              aria-current={current.id === section.id ? 'true' : undefined}
              onClick={() => {
                setSelected(section.id);
                setPage(0);
              }}
            >
              <span>
                {section.id === '' ? (
                  <>
                    <BookOpen size={16} aria-hidden="true" />
                    {t('web.summaryOverview')}
                  </>
                ) : (
                  section.name
                )}
              </span>
              {section.pages !== undefined && (
                <small title={t('web.summaryPages', { count: section.pages })}>
                  {section.pages.toLocaleString()}
                </small>
              )}
            </button>
          ))}
          {!matches.length && <p className="field-hint">{t('web.summaryNoMatch')}</p>}
        </nav>
      </aside>
      <section className="web-summary-main" aria-label={title}>
        <header className="web-summary-heading">
          <div>
            <h3>{title}</h3>
          </div>
          <span className="web-summary-meta">
            {t('web.summaryFindings', { count: current.total })}
            {current.pages !== undefined && ` · ${t('web.summaryPages', { count: current.pages })}`}
          </span>
        </header>
        <div className="web-summary-content" key={`${current.id}-${at}`}>
          {read.isPending && <DocumentLoading label={t('web.summaryLoading')} />}
          {read.isError && <LoadError error={read.error} onRetry={() => void read.refetch()} />}
          <ol className="web-summary-findings" start={start + 1}>
            {read.data?.items.map((finding, index) => {
              const sources = finding.links.flatMap((link) => {
                try {
                  const url = new URL(link);
                  return ['https:', 'http:'].includes(url.protocol) ? [url] : [];
                } catch {
                  return [];
                }
              });
              return (
                <li key={start + index}>
                  <span className="web-summary-number" aria-hidden="true">
                    {String(start + index + 1).padStart(2, '0')}
                  </span>
                  <div className="web-summary-finding">
                    <ModelMarkdown
                      text={finding.text}
                      fallback={
                        <div
                          className="web-summary-placeholder"
                          role="status"
                          aria-label={t('web.summaryLoading')}
                        />
                      }
                    />
                    {!!sources.length && (
                      <details className="web-summary-sources">
                        <summary>{t('web.summarySources', { count: sources.length })}</summary>
                        <ul>
                          {sources.map((url) => (
                            <li key={url.href}>
                              <a
                                href={url.href}
                                title={url.href}
                                target="_blank"
                                rel="noopener noreferrer nofollow"
                              >
                                <ExternalLink size={12} aria-hidden="true" />
                                <span>
                                  {url.host}
                                  {url.pathname}
                                </span>
                              </a>
                            </li>
                          ))}
                        </ul>
                      </details>
                    )}
                  </div>
                </li>
              );
            })}
          </ol>
          {!current.total && <p className="field-hint">{t('web.summaryEmpty')}</p>}
        </div>
        <footer className="web-summary-footer">
          <span aria-live="polite">
            {current.total
              ? t('list.range', { from: start + 1, to: end, total: current.total })
              : '0'}
          </span>
          <div>
            <button
              type="button"
              aria-label={t('list.previous')}
              disabled={at === 0}
              onClick={() => setPage(at - 1)}
            >
              <ChevronLeft size={16} />
            </button>
            <span>
              {at + 1} / {last + 1}
            </span>
            <button
              type="button"
              aria-label={t('list.next')}
              disabled={at === last}
              onClick={() => setPage(at + 1)}
            >
              <ChevronRight size={16} />
            </button>
          </div>
        </footer>
      </section>
    </div>
  );
}
