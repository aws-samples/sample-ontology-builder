import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { afterEach, vi } from 'vitest';
import { knowledgeApi, type KnowledgeVersion } from '../../lib/knowledge';
import {
  contextApi,
  type CollectionEvidence,
  type ContextDataset,
  type ContextReview,
  type ContextBinding,
} from '../../lib/source-context';
import { SourceContextReviewDialog } from './SourceContextReview';
import { ContextFields } from './ContextFields';

afterEach(() => vi.restoreAllMocks());

const collection = (id: string, service: string, name: string) => ({
  id,
  group: '',
  service,
  name,
  label: '',
  description: '',
});
const evidence = (id: string, name: CollectionEvidence['name'], matched: number) => ({
  collection: id,
  name,
  matched,
  declared: 10,
  covered: matched,
  fields: 11,
  incompatible: 0,
  distinct_matched: matched - 2,
  distinct_declared: 8,
  other_service: false,
  score: 1,
});
const dataset = (stem: string, collectionId: string | null): ContextDataset => ({
  id: `upload-${stem}`,
  source_id: 's',
  upload_id: `upload-${stem}`,
  file_name: `${stem}.jsonl`,
  origin: { relative_path: '', service: '', region: '', collection: '' },
  root_table: `files.${stem}`,
  tables: [`files.${stem}`],
  collection_id: collectionId,
  suggested_collections: [],
});

function review(): ContextReview {
  return {
    draft: {
      id: 'context',
      source_id: 's',
      phase: 'review',
      version: 7,
      created_at: '2026-10-11T00:00:00Z',
      updated_at: '2026-10-11T00:00:00Z',
      materials: [{ document_id: 'doc', purpose: 'schema' }],
      material_refs: [
        {
          document_id: 'doc',
          purpose: 'schema',
          analysis_version: 1,
          name: '명세.xlsx',
          file_version: 'v',
          sha256: 'h',
          parser_version: 'source-context-1',
        },
      ],
      confirmed_revision: '',
      analysis_id: '',
      base_version: null,
      error: '',
      analysis_status: '',
      knowledge_version: null,
      candidate: false,
    },
    datasets: [
      dataset('aiready_jai_agent_errors', 'jai-errors'),
      dataset('aiready_devices', null),
      dataset('aiready_tmp_export', null),
    ],
    matches: [
      {
        dataset: 'upload-aiready_jai_agent_errors',
        basis: 'auto',
        collection: 'jai-errors',
        candidates: [evidence('jai-errors', 'service', 9)],
      },
      {
        dataset: 'upload-aiready_devices',
        basis: 'ambiguous',
        collection: null,
        candidates: [evidence('jai-devices', 'suffix', 8), evidence('moa-devices', 'suffix', 8)],
      },
      { dataset: 'upload-aiready_tmp_export', basis: 'none', collection: null, candidates: [] },
    ],
    matched: true,
    choices: [],
    collections: [
      collection('jai-errors', 'JAI', 'agent_errors'),
      collection('jai-devices', 'JAI', 'devices'),
      collection('moa-devices', 'MOA', 'devices'),
    ],
    terms: [],
    term_definitions: {},
    term_alternatives: {},
    counts: { exact: 9 },
    accepted: 9,
    open_conflicts: 0,
    warnings: [],
    analysis: null,
  };
}

function open() {
  vi.spyOn(contextApi, 'get').mockResolvedValue(review());
  const save = vi.spyOn(contextApi, 'review').mockResolvedValue(review());
  const cache = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={cache}>
      <SourceContextReviewDialog projectId="p" draftId="context" onClose={() => {}} />
    </QueryClientProvider>,
  );
  return save;
}

test('the review leads with what was bound by itself and opens only what needs the person', async () => {
  open();
  const summary = await screen.findByRole('region', { name: '검토 요약' });
  const stat = (name: string) => within(summary).getByText(name).nextSibling;
  expect(stat('자동 연결')).toHaveTextContent('1');
  expect(stat('확인 필요')).toHaveTextContent('1');
  expect(stat('연결할 명세 없음')).toHaveTextContent('1');
  // Each step says what is left: the data tab one file, the others nothing.
  expect(screen.getByRole('tab', { name: /데이터 연결/ })).toHaveTextContent('확인 필요 1개');
  expect(screen.getByRole('tab', { name: /필드 설명/ })).toHaveTextContent('확인할 것 없음');
  // Bound by itself: folded away, its reason in one chip.
  const bound = screen.getByText('aiready_jai_agent_errors.jsonl').closest('details')!;
  expect(bound).not.toHaveAttribute('open');
  expect(within(bound).getByText('이름·필드 9/10 일치')).toBeInTheDocument();
  // Only the person can tell these apart: both offered, open, none chosen.
  const choices = screen.getByRole('group', { name: 'aiready_devices.jsonl의 명세' });
  expect(choices.closest('details')).toBeNull();
  expect(within(choices).getByRole('button', { name: /JAI · devices/ })).toBeInTheDocument();
  expect(within(choices).getByRole('button', { name: /MOA · devices/ })).toBeInTheDocument();
  expect(
    screen.getByText('정하지 않은 항목 1개 · 적용해도 이 항목은 연결하지 않은 채 둡니다'),
  ).toBeVisible();
  // No range asked of any row until the person opens one.
  expect(screen.queryByLabelText('범위·지역 (선택)')).not.toBeInTheDocument();
});

test('a candidate chosen is the persons, sent with the choices they made before', async () => {
  const save = open();
  const choices = await screen.findByRole('group', { name: 'aiready_devices.jsonl의 명세' });
  await userEvent.click(within(choices).getByRole('button', { name: /MOA · devices/ }));
  expect(save).toHaveBeenCalledWith('p', 'context', {
    version: 7,
    choices: [
      { dataset: 'upload-aiready_devices', collection: 'moa-devices', service: 'MOA', pin: true },
    ],
  });
});

test('a person can unbind an automatic choice, and a range alone leaves it automatic', async () => {
  const save = open();
  await userEvent.click(await screen.findByText('자동으로 연결된 파일'));
  await userEvent.click(
    screen.getByRole('button', { name: 'aiready_jai_agent_errors.jsonl 연결 변경' }),
  );
  await userEvent.type(screen.getByLabelText('범위·지역 (선택)'), 'kr');
  await userEvent.click(screen.getByRole('button', { name: '저장' }));
  expect(save).toHaveBeenLastCalledWith('p', 'context', {
    version: 7,
    choices: [
      { dataset: 'upload-aiready_jai_agent_errors', collection: null, region: 'kr', pin: false },
    ],
  });
  await userEvent.click(
    screen.getByRole('button', { name: 'aiready_jai_agent_errors.jsonl 연결 변경' }),
  );
  await userEvent.selectOptions(
    screen.getByLabelText('aiready_jai_agent_errors.jsonl의 명세'),
    '연결하지 않음',
  );
  await userEvent.click(screen.getByRole('button', { name: '저장' }));
  expect(save).toHaveBeenLastCalledWith('p', 'context', {
    version: 7,
    choices: [
      {
        dataset: 'upload-aiready_jai_agent_errors',
        collection: null,
        service: null,
        region: '',
        pin: true,
      },
    ],
  });
});

test('applying confirms and analyses in one step', async () => {
  open();
  const confirmed = { ...review(), draft: { ...review().draft, phase: 'confirmed' as const } };
  confirmed.draft.version = 8;
  const confirm = vi.spyOn(contextApi, 'confirm').mockResolvedValue(confirmed);
  const analyze = vi.spyOn(contextApi, 'analyze').mockResolvedValue(confirmed);
  await userEvent.click(await screen.findByRole('button', { name: '적용' }));
  expect(confirm).toHaveBeenCalledWith('p', 'context', 7);
  expect(analyze).toHaveBeenCalledWith('p', 'context', 8);
});

function analysed(status: KnowledgeVersion['status']) {
  const made = {
    ...review(),
    draft: { ...review().draft, phase: 'analyzing' as const, analysis_id: 'run-1' },
    analysis: {
      id: 'run-1',
      status: 'succeeded',
      candidate: true,
      knowledge_version: 19,
    } as unknown as ContextReview['analysis'],
  };
  vi.spyOn(contextApi, 'get').mockResolvedValue(made);
  vi.spyOn(knowledgeApi, 'versions').mockResolvedValue({
    versions: [{ version: 19, status } as KnowledgeVersion],
  });
  const router = createMemoryRouter(
    [
      {
        path: '/projects/:projectId',
        element: <SourceContextReviewDialog projectId="p" draftId="context" onClose={() => {}} />,
      },
    ],
    { initialEntries: ['/projects/p?open=databases&source=s1'] },
  );
  const cache = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={cache}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return router;
}

test('a candidate the analysis made links straight to its review in the knowledge window', async () => {
  const router = analysed('candidate');
  expect(await screen.findByText('후보 지식 v19 생성됨')).toBeInTheDocument();
  await userEvent.click(await screen.findByRole('link', { name: '후보 v19 검토하기' }));
  expect(router.state.location.pathname).toBe('/projects/p');
  expect(router.state.location.search).toBe('?open=knowledge&version=19');
});

test('a candidate applied or discarded since is said so, with no review to open', async () => {
  analysed('published');
  expect(await screen.findByText('지식 v19에 반영됨')).toBeInTheDocument();
  expect(screen.queryByRole('link', { name: /검토하기/ })).toBeNull();
});

test('conflict alternatives past the first hundred remain in the same selectable group', async () => {
  const ids = Array.from({ length: 102 }, (_, i) => `binding-${i}`);
  const bindings = ids.map((id, i) => ({
    id,
    conflicts: ids.filter((other) => other !== id),
    material: 'doc',
    collection: collection('c', 'service', 'name'),
    claim: {
      path: ['k:status'],
      description: `definition ${i}`,
      citation: { quote: `quote ${i}`, sheet: '', cell: '' },
    },
    targets: [{ table: 'db.records', column: 'status' }],
  })) as unknown as ContextBinding[];
  const read = vi
    .spyOn(contextApi, 'bindings')
    .mockImplementation(async (_project, _draft, version, start = 0) => ({
      version,
      bindings: bindings.slice(start, start + 100),
      total: 102,
      next: start === 0 ? 100 : null,
    }));
  const save = vi.fn();
  const cache = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={cache}>
      <ContextFields
        projectId="p"
        view={{ ...review(), counts: { conflict: 102 }, open_conflicts: 102 }}
        disabled={false}
        save={save}
      />
    </QueryClientProvider>,
  );
  await userEvent.click(await screen.findByRole('button', { name: /definition 101/ }));
  expect(read.mock.calls.map((call) => call[3])).toEqual([0, 100]);
  expect(save).toHaveBeenCalledWith({ resolved: ['binding-101'] });
  expect(document.querySelectorAll('.context-card')).toHaveLength(1);
});
