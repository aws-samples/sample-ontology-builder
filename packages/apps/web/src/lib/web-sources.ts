import { request } from './api';

export type WebPhase =
  'previewing' | 'previewed' | 'crawling' | 'over_cap' | 'imported' | 'summarizing' | 'failed';
export type WebCaps = { pages: number; tokens: number; usd: number };
export type WebSource = {
  id: string;
  start_url: string;
  version: number;
  phase: WebPhase;
  error: string;
  listed: number;
  in_scope: number;
  robots_blocked: number;
  sections: string[];
  caps: WebCaps;
  round: number;
  fetched: number;
  known: number;
  failed_pages: number;
  measured_usd: number;
  measured_tokens: number;
  refresh: boolean;
  unchanged: number;
  new_pages: number;
  summary_key: string;
  collection_id: string;
  import_id: string;
};
export type WebSection = {
  name: string;
  pages: number;
  lastmod: [string, string] | null;
  children: WebSection[];
};
export type WebPreview = {
  mode: 'sitemap' | 'links';
  sitemaps: string[];
  sitemap_errors: { url: string; error: string }[];
  left_out: Record<string, number>;
  sections: WebSection;
  estimate: {
    pages: number;
    tokens: number;
    fetch_minutes: number;
    upper_bound_all_sonnet_full: { dollars: number; hours: number };
  };
};
export type WebView = {
  source: WebSource;
  preview: WebPreview | null;
  report: unknown;
  /** Why its import stopped reading ([job.budget_reached] …), or empty. */
  stopped?: string;
};
export type WebSummaryPage = {
  sections: { id: string; name: string; pages?: number; total: number }[];
  section: string;
  offset: number;
  total: number;
  items: { text: string; links: string[] }[];
};

export const DEFAULT_CAPS: WebCaps = { pages: 5000, tokens: 5_000_000, usd: 200 };

export const webKeys = {
  all: (p: string) => ['project', p, 'web-sources'] as const,
  one: (p: string, id: string) => ['project', p, 'web-sources', id] as const,
};
const root = (p: string) => `/projects/${encodeURIComponent(p)}/web-sources`;
const post = <T>(path: string, body: unknown) =>
  request<T>(path, { method: 'POST', body: JSON.stringify(body) });

export const webApi = {
  list: (p: string, signal?: AbortSignal) => request<{ sources: WebSource[] }>(root(p), { signal }),
  create: (p: string, start_url: string) => post<{ source: WebSource }>(root(p), { start_url }),
  read: (p: string, id: string, signal?: AbortSignal) =>
    request<WebView>(`${root(p)}/${encodeURIComponent(id)}?details=false`, { signal }),
  start: (p: string, source: WebSource, sections: string[], caps: WebCaps) =>
    post<{ source: WebSource }>(`${root(p)}/${encodeURIComponent(source.id)}/start`, {
      version: source.version,
      sections,
      caps,
      confirm: true,
    }),
  refresh: (p: string, source: WebSource, caps?: WebCaps) =>
    post<{ source: WebSource }>(`${root(p)}/${encodeURIComponent(source.id)}/refresh`, {
      version: source.version,
      ...(caps ? { caps } : {}),
    }),
  askSummary: (p: string, source: WebSource) =>
    post<{ source: WebSource }>(`${root(p)}/${encodeURIComponent(source.id)}/summary`, {
      version: source.version,
    }),
  summary: (p: string, id: string) =>
    request<{ markdown: string }>(`${root(p)}/${encodeURIComponent(id)}/summary`),
  summaryPage: (p: string, id: string, section: string, offset: number, signal?: AbortSignal) =>
    request<WebSummaryPage>(
      `${root(p)}/${encodeURIComponent(id)}/summary?${new URLSearchParams({
        paged: 'true',
        section,
        offset: String(offset),
        limit: '6',
      })}`,
      { signal },
    ),
  raiseCaps: (p: string, source: WebSource, caps: WebCaps) =>
    post<{ source: WebSource }>(`${root(p)}/${encodeURIComponent(source.id)}/caps`, {
      version: source.version,
      caps,
    }),
};

/** Whether the worker is still at it: polled until it is not. */
export const webWorking = (source?: WebSource) =>
  !!source && ['previewing', 'crawling', 'summarizing'].includes(source.phase);

/** The pages of the sections chosen (none chosen: all of them). */
export function chosenPages(preview: WebPreview, chosen: string[]): number {
  if (!chosen.length) return preview.sections.pages;
  return preview.sections.children
    .filter((s) => chosen.includes(s.name))
    .reduce((sum, s) => sum + s.pages, 0);
}
