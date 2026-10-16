import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, test, vi } from 'vitest';
import { documentReference, ProposalEvidence } from './ProposalEvidence';

afterEach(() => vi.unstubAllGlobals());

function deferredResponse() {
  let resolve!: (response: Response) => void;
  const promise = new Promise<Response>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}

test('keeps the loading view until both document metadata and source text arrive', async () => {
  const metadata = deferredResponse();
  const contents = deferredResponse();
  const askedForText = vi.fn();
  const location = { index: 0, kind: 'section', page: null, start_s: null, end_s: null };
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) => {
      if (url.endsWith('/documents/d1')) return metadata.promise;
      if (url.includes('/outline'))
        return Response.json({
          document_id: 'd1',
          analysis_version: 1,
          items: [{ ...location, title: 'Source', has_image: false, evidence: 0, summary: '' }],
        });
      askedForText();
      return contents.promise;
    }),
  );
  const { container } = render(
    <QueryClientProvider client={new QueryClient()}>
      <ProposalEvidence projectId="p1" references={['document:d1#analysis-1/segment-0']} />
    </QueryClientProvider>,
  );
  await userEvent.click(screen.getByRole('button', { name: '근거 1 · 구간 1' }));
  expect(screen.getByRole('status')).toHaveTextContent('문서를 불러오는 중');
  expect(container.querySelector('.document-viewer')).toBeNull();
  await act(async () =>
    metadata.resolve(
      Response.json({
        id: 'd1',
        name: 'glossary.md',
        media_type: 'text/markdown',
        analysis_version: 1,
      }),
    ),
  );
  await waitFor(() => expect(askedForText).toHaveBeenCalled());
  expect(screen.getByRole('status')).toHaveTextContent('문서를 불러오는 중');
  expect(container.querySelector('.document-viewer')).toBeNull();
  await act(async () =>
    contents.resolve(
      Response.json({
        total: 1,
        segments: [
          { ...location, title: 'Source', text: '**Ready source**', blocks: [], image_key: null },
        ],
      }),
    ),
  );
  expect(await screen.findByText('Ready source')).toBeVisible();
  expect(screen.queryByText('문서를 불러오는 중')).not.toBeInTheDocument();
});

test('document evidence preserves its version and rejects unsupported references', () => {
  expect(documentReference('document:d1#analysis-3/segment-12')).toEqual({
    documentId: 'd1',
    version: 3,
    segment: 12,
  });
  expect(documentReference('document:d1#segment-0')).toEqual({
    documentId: 'd1',
    version: undefined,
    segment: 0,
  });
  expect(documentReference('document:d1#analysis-0/segment-0')).toBeNull();
  expect(documentReference('document:d1#analysis-3/segment-1/extra')).toBeNull();
  expect(documentReference('https://example.com')).toBeNull();
});

test('a missing cited analysis reports its error without fetching newer content', async () => {
  const requests: string[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) => {
      requests.push(url);
      if (url.endsWith('/documents/d1')) {
        return Response.json({ id: 'd1', name: 'glossary.md', analysis_version: 5 });
      }
      return Response.json({ detail: '분석 버전을 찾을 수 없습니다.' }, { status: 404 });
    }),
  );
  render(
    <QueryClientProvider client={new QueryClient()}>
      <ProposalEvidence projectId="p1" references={['document:d1#analysis-2/segment-0']} />
    </QueryClientProvider>,
  );
  expect(requests).toEqual([]);
  await userEvent.click(screen.getByRole('button', { name: '근거 1 · 구간 1' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('분석 버전을 찾을 수 없습니다.');
  expect(requests.sort()).toEqual([
    '/api/projects/p1/documents/d1',
    '/api/projects/p1/documents/d1/outline?version=2',
  ]);
});
