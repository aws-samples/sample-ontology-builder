import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, vi } from 'vitest';
import { ApiError } from '../../lib/api';
import { documentsApi, type DocumentRecord } from '../../lib/documents';
import { contextApi, type ContextReview, type ContextBinding } from '../../lib/source-context';
import { SourceContextFields } from './SourceContextFields';
import { SourceContextReviewDialog } from './SourceContextReview';

afterEach(() => vi.restoreAllMocks());

const material = {
  document_id: 'doc',
  purpose: 'schema' as const,
  analysis_version: 1,
  name: 'schema.xlsx',
  file_version: 'one',
  sha256: 'hash',
  parser_version: 'source-context-1',
};
const collection = {
  id: 'profiles',
  group: '',
  service: 'Enrollment',
  name: 'profiles',
  label: '',
  description: '',
};
const term = {
  term: '등록 프로파일',
  meaning: '등록 서비스의 원장',
  synonyms: ['Enrollment profiles'],
  collections: ['profiles'],
  requirement: 'resource' as const,
  proof: 'unknown' as const,
  evidence_bindings: [],
  citations: [],
};
const initial: ContextReview = {
  draft: {
    id: 'context',
    source_id: 'source',
    phase: 'review',
    version: 3,
    created_at: '2026-10-01T00:00:00Z',
    updated_at: '2026-10-01T00:00:00Z',
    materials: [{ document_id: 'doc', purpose: 'schema' }],
    material_refs: [material],
    confirmed_revision: '',
    analysis_id: '',
    base_version: 1,
    error: '',
    analysis_status: '',
    knowledge_version: null,
    candidate: false,
  },
  datasets: [
    {
      id: 'input',
      source_id: 'source',
      upload_id: 'input',
      file_name: 'profiles.json',
      origin: {
        relative_path: 'Enrollment/EU/profiles.json',
        service: '',
        region: '',
        collection: '',
      },
      root_table: 'db.profiles',
      tables: ['db.profiles', 'db.profiles_items'],
      collection_id: 'profiles',
      suggested_collections: ['profiles'],
    },
  ],
  matches: [
    {
      dataset: 'input',
      basis: 'auto',
      collection: 'profiles',
      candidates: [
        {
          collection: 'profiles',
          name: 'exact',
          matched: 1,
          declared: 1,
          covered: 1,
          fields: 2,
          incompatible: 0,
          distinct_matched: 1,
          distinct_declared: 1,
          other_service: false,
          score: 1.85,
        },
      ],
    },
  ],
  matched: true,
  choices: [],
  collections: [collection],
  terms: [term],
  term_definitions: {},
  term_alternatives: {},
  counts: { exact: 1 },
  accepted: 1,
  open_conflicts: 0,
  warnings: [],
  analysis: null,
};
const binding: ContextBinding = {
  id: 'field',
  material: 'doc',
  collection,
  status: 'exact',
  accepted: true,
  reason: '',
  conflicts: [],
  resolved: false,
  claim: {
    id: 'claim',
    collection: 'profiles',
    kind: 'field',
    path: ['k:assignedAt'],
    physical_name: '',
    declared_type: 'Date',
    description: '할당 시각',
    key_note: '',
    term: '',
    synonyms: [],
    citation: {
      document_id: 'doc',
      analysis_version: 1,
      segment: 0,
      quote: '<b>할당 시각</b>',
      start: 0,
      end: 12,
      sheet: 'Schema',
      row: 2,
      cell: 'E2',
    },
  },
  targets: [
    {
      dataset: 'input',
      table: 'db.profiles',
      column: 'assigned_at',
      path: ['k:assignedAt'],
      type: 'timestamp',
    },
  ],
};

function wrap(
  node: React.ReactNode,
  cache = new QueryClient({ defaultOptions: { queries: { retry: false } } }),
) {
  return render(<QueryClientProvider client={cache}>{node}</QueryClientProvider>);
}

test('review distinguishes input files, physical tables and source evidence without rendering its HTML', async () => {
  vi.spyOn(contextApi, 'get').mockResolvedValue(structuredClone(initial));
  vi.spyOn(contextApi, 'bindings').mockResolvedValue({
    version: 3,
    bindings: [binding],
    total: 1,
    next: null,
  });
  wrap(<SourceContextReviewDialog projectId="p" draftId="context" onClose={() => {}} />);
  const summary = await screen.findByRole('region', { name: '검토 요약' });
  expect(within(summary).getByText('자동 연결').nextSibling).toHaveTextContent('1');
  // The file by its own name; the physical table it became is said beside it.
  const file = screen.getByText('profiles.json');
  expect(file.closest('[title]')).toHaveAttribute('title', '실제 테이블 db.profiles · 테이블 2개');
  expect(screen.getByText('이름·필드 1/1 일치')).toBeInTheDocument();
  await userEvent.click(screen.getByRole('tab', { name: /필드 설명/ }));
  await userEvent.click(screen.getByText('적용할 설명'));
  expect(await screen.findByText('db.profiles.assigned_at')).toBeInTheDocument();
  await userEvent.click(screen.getByText('원문 근거 · Schema · E2'));
  expect(screen.getByText('<b>할당 시각</b>')).toBeInTheDocument();
  expect(screen.getByText('<b>할당 시각</b>').querySelector('b')).toBeNull();
});

test('a stale review keeps what was typed and does not confirm it', async () => {
  vi.spyOn(contextApi, 'get').mockResolvedValue(structuredClone(initial));
  vi.spyOn(contextApi, 'review').mockRejectedValue(
    new ApiError(409, '다른 검토가 먼저 저장되었습니다.'),
  );
  const confirm = vi.spyOn(contextApi, 'confirm');
  wrap(<SourceContextReviewDialog projectId="p" draftId="context" onClose={() => {}} />);
  await screen.findByRole('region', { name: '검토 요약' });
  await userEvent.click(screen.getByRole('tab', { name: /업무 용어/ }));
  await userEvent.click(screen.getByRole('button', { name: '등록 프로파일 수정' }));
  const meaning = screen.getByLabelText('뜻·판단 기준');
  await userEvent.clear(meaning);
  await userEvent.type(meaning, '할당 단말이 하나 이상 있는 프로파일');
  // Applying keeps what was typed first; refused, nothing is confirmed.
  await userEvent.click(screen.getByRole('button', { name: '적용' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('다른 검토가 먼저 저장되었습니다.');
  expect(meaning).toHaveValue('할당 단말이 하나 이상 있는 프로파일');
  expect(confirm).not.toHaveBeenCalled();
});

test('choosing a definition sends only that alternative scope and citations', async () => {
  const a = {
    ...term,
    term: '고객',
    meaning: '정의 A',
    collections: ['a'],
    citation: { ...binding.claim.citation, quote: '원문 A' },
    citations: [{ ...binding.claim.citation, quote: '원문 A' }],
  };
  const b = {
    ...a,
    meaning: '정의 B',
    collections: ['b'],
    citation: { ...binding.claim.citation, quote: '원문 B' },
    citations: [{ ...binding.claim.citation, quote: '원문 B' }],
  };
  const view: ContextReview = {
    ...structuredClone(initial),
    collections: [
      { ...collection, id: 'a' },
      { ...collection, id: 'b' },
    ],
    terms: [{ ...a, meaning: '정의 A\n\n다른 자료의 정의: 정의 B', collections: ['a', 'b'] }],
    term_definitions: { 고객: [a.meaning, b.meaning] },
    term_alternatives: { 고객: [a, b] },
  };
  vi.spyOn(contextApi, 'get').mockResolvedValue(view);
  const save = vi.spyOn(contextApi, 'review').mockResolvedValue({
    ...view,
    terms: [a],
    term_definitions: {},
  });
  wrap(<SourceContextReviewDialog projectId="p" draftId="context" onClose={() => {}} />);
  await screen.findByRole('region', { name: '검토 요약' });
  await userEvent.click(screen.getByRole('tab', { name: /업무 용어/ }));
  await userEvent.click(screen.getByRole('button', { name: /정의 A/ }));
  await userEvent.click(screen.getByRole('button', { name: '업무 용어 저장' }));
  await waitFor(() => expect(save).toHaveBeenCalled());
  expect(save.mock.calls[0][2].terms).toEqual([a]);
});

test('attachments read automatically, reserve before completion and keep IDs with the same name', async () => {
  vi.spyOn(contextApi, 'capabilities').mockResolvedValue({ enabled: true, can_review: true });
  vi.spyOn(contextApi, 'list').mockResolvedValue({ drafts: [] });
  const events: string[] = [];
  const makeDocument = (id: string): DocumentRecord => ({
    id,
    project_id: 'p',
    name: 'same.xlsx',
    media_type: 'application/octet-stream',
    size: 1,
    uploaded_by: 'editor',
    uploaded_at: '2026-10-01T00:00:00Z',
    status: 'uploaded',
    stage: null,
    segments: 0,
    extracted: 0,
    analysis_version: null,
    error: '',
  });
  vi.spyOn(documentsApi, 'tickets').mockImplementation(async () => {
    events.push('tickets');
    return ['first', 'second'].map((id) => ({ document: makeDocument(id), url: id }));
  });
  const create = vi.spyOn(contextApi, 'create').mockImplementation(async () => {
    events.push('reserve');
    return {
      ...structuredClone(initial),
      draft: { ...initial.draft, phase: 'waiting_documents', source_id: '' },
    };
  });
  vi.spyOn(documentsApi, 'send').mockImplementation(async ({ document }) => {
    events.push(`put:${document.id}`);
  });
  vi.spyOn(documentsApi, 'get').mockImplementation(async (_project, id) => makeDocument(id));
  vi.spyOn(documentsApi, 'complete').mockImplementation(async (_project, id) => {
    events.push(`complete:${id}`);
    return { ...makeDocument(id), status: 'analyzed' };
  });
  vi.spyOn(contextApi, 'get').mockResolvedValue({
    ...structuredClone(initial),
    draft: { ...initial.draft, phase: 'ready', source_id: '' },
  });
  const changed = vi.fn();
  wrap(<SourceContextFields projectId="p" onChange={changed} />);
  const picker = await screen.findByLabelText('설명 자료 첨부');
  fireEvent.change(picker, {
    target: { files: [new File(['x'], 'same.xlsx'), new File(['y'], 'same.xlsx')] },
  });
  expect(screen.queryByRole('combobox')).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: '자료 올리기' }));
  await waitFor(() => expect(events).toContain('complete:second'));
  expect(create.mock.calls[0][2]).toEqual([
    { document_id: 'first', purpose: 'guide' },
    { document_id: 'second', purpose: 'guide' },
  ]);
  expect(events.indexOf('reserve')).toBeLessThan(events.indexOf('put:first'));
  expect(events.indexOf('reserve')).toBeLessThan(events.indexOf('complete:second'));
  await waitFor(() =>
    expect(changed).toHaveBeenLastCalledWith({ draftId: 'context', hasFiles: true, ready: true }),
  );
});

test('confirmed documentation is readable with writers disabled and cannot be edited', async () => {
  const view = structuredClone(initial);
  view.draft.phase = 'confirmed';
  view.draft.confirmed_revision = 'revision';
  vi.spyOn(contextApi, 'get').mockResolvedValue(view);
  wrap(
    <SourceContextReviewDialog
      projectId="p"
      draftId="context"
      writable={false}
      onClose={() => {}}
    />,
  );
  await screen.findByRole('region', { name: '검토 요약' });
  await userEvent.click(screen.getByRole('tab', { name: /업무 용어/ }));
  const panel = screen.getByRole('tabpanel', { name: /업무 용어/ });
  await userEvent.click(within(panel).getByRole('button', { name: '등록 프로파일 수정' }));
  expect(within(panel).getByLabelText('뜻·판단 기준')).toBeDisabled();
  expect(screen.queryByRole('button', { name: '적용' })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: '확정한 설명으로 분석' })).not.toBeInTheDocument();
});

test('a draft whose preparation failed opens to its documents, the failed one named', async () => {
  const view = structuredClone(initial);
  view.draft.phase = 'failed';
  view.draft.material_refs = [];
  view.draft.error = '일부만 분석한 문서는 설명 자료로 확정할 수 없습니다.';
  view.datasets = [];
  vi.spyOn(contextApi, 'get').mockResolvedValue(view);
  vi.spyOn(documentsApi, 'get').mockResolvedValue({
    id: 'doc',
    project_id: 'p',
    name: 'schema.xlsx',
    media_type: 'application/octet-stream',
    size: 1,
    uploaded_by: 'editor',
    uploaded_at: '2026-10-01T00:00:00Z',
    status: 'analyzed',
    stage: 'done',
    segments: 4,
    extracted: 4,
    analysis_version: 1,
    error: '',
    failed_batches: { '2': 'cut' },
  });
  wrap(<SourceContextReviewDialog projectId="p" draftId="context" onClose={() => {}} />);
  const alert = await screen.findByRole('alert');
  await waitFor(() => expect(alert).toHaveTextContent('schema.xlsx 문서를 다시 분석해 주세요.'));
  expect(within(alert).getByRole('button', { name: '자료 준비 다시 시도' })).toBeInTheDocument();
  // One retry, the one that analyses the failed document again: none in the footer.
  expect(screen.getAllByRole('button', { name: '자료 준비 다시 시도' })).toHaveLength(1);
  expect(screen.queryByRole('tab')).not.toBeInTheDocument();
});

test('a review of 821 terms renders, and dropping the conflicting ones saves the rest whole', async () => {
  // A customer's specs: field names and code values two materials define differently.
  const conflicting = Array.from({ length: 231 }, (_, i) => ({
    ...term,
    term: `field_${i}`,
    meaning: `정의 ${i}\n\n다른 자료의 정의: 다른 정의 ${i}`,
    collections: [],
    requirement: 'definition' as const,
  }));
  const settled = Array.from({ length: 590 }, (_, i) => ({
    ...term,
    term: `term_${i}`,
    meaning: `정의 ${i}`,
    requirement: 'definition' as const,
  }));
  const view: ContextReview = {
    ...structuredClone(initial),
    terms: [...conflicting, ...settled],
    term_definitions: Object.fromEntries(
      conflicting.map((t, i) => [t.term, [`정의 ${i}`, `다른 정의 ${i}`]]),
    ),
  };
  vi.spyOn(contextApi, 'get').mockResolvedValue(view);
  const save = vi.spyOn(contextApi, 'review').mockResolvedValue(view);
  wrap(<SourceContextReviewDialog projectId="p" draftId="context" onClose={() => {}} />);
  await screen.findByRole('region', { name: '검토 요약' });
  const began = performance.now();
  await userEvent.click(screen.getByRole('tab', { name: /업무 용어/ }));
  const removes = await screen.findAllByRole('button', { name: '용어 제외' });
  expect(removes).toHaveLength(231);
  // Every row is on the page: 821 rows open in well under the test's timeout.
  expect(performance.now() - began).toBeLessThan(10_000);
  fireEvent.click(removes[0]);
  await userEvent.click(screen.getByRole('button', { name: '업무 용어 저장' }));
  await waitFor(() => expect(save).toHaveBeenCalled());
  const sent = save.mock.calls[0][2].terms!;
  expect(sent).toHaveLength(820); // more than the 300 the API once took
  expect(sent.some((t) => t.term === 'field_0')).toBe(false);
}, 30_000);
