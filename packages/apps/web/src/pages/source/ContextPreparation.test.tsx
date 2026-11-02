import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, vi } from 'vitest';
import i18n from '../../i18n';
import { documentsApi, type DocumentRecord } from '../../lib/documents';
import { contextApi, type ContextReview } from '../../lib/source-context';
import { ContextPreparation, type Upload } from './ContextPreparation';

afterEach(() => vi.restoreAllMocks());

function doc(id: string, name: string, change: Partial<DocumentRecord> = {}): DocumentRecord {
  return {
    id,
    project_id: 'p',
    name,
    media_type: 'application/pdf',
    size: 1,
    uploaded_by: 'editor',
    uploaded_at: '2026-10-01T00:00:00Z',
    status: 'analyzed',
    stage: 'done',
    segments: 10,
    extracted: 10,
    analysis_version: 1,
    error: '',
    ...change,
  };
}

function draft(phase: ContextReview['draft']['phase'], change = {}): ContextReview {
  return {
    draft: {
      id: 'context',
      source_id: 'source',
      phase,
      version: 4,
      created_at: '2026-10-01T00:00:00Z',
      updated_at: '2026-10-01T00:00:00Z',
      materials: [
        { document_id: 'schema', purpose: 'schema' },
        { document_id: 'guide', purpose: 'guide' },
      ],
      material_refs: [],
      confirmed_revision: '',
      analysis_id: '',
      base_version: null,
      error: '',
      analysis_status: '',
      knowledge_version: null,
      candidate: false,
      ...change,
    },
    datasets: [],
    matches: [],
    matched: false,
    choices: [],
    collections: [],
    terms: [],
    term_definitions: {},
    term_alternatives: {},
    counts: {},
    accepted: 0,
    open_conflicts: 0,
    warnings: [],
    analysis: null,
  };
}

function documents(...records: DocumentRecord[]) {
  return vi
    .spyOn(documentsApi, 'get')
    .mockImplementation(async (_project, id) => records.find((record) => record.id === id)!);
}

function show(view: ContextReview, onReplace = vi.fn(), uploads: Upload[] = []) {
  const cache = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={cache}>
      <ContextPreparation
        projectId="p"
        view={view}
        readyHint="데이터와 맞춰볼 준비가 됐습니다."
        onReplace={onReplace}
        uploads={uploads}
      />
    </QueryClientProvider>,
  );
  return onReplace;
}

const row = (name: string) => screen.getByText(name).closest('li')!;
/** Each document is read on its own: wait for all of them. */
const loaded = (...names: string[]) => Promise.all(names.map((name) => screen.findByText(name)));

test('waiting: every document says it waits, the heading counts none analysed yet', async () => {
  documents(
    doc('schema', 'schema.xlsx', { status: 'uploaded', stage: null }),
    doc('guide', 'guide.pdf', { status: 'uploaded', stage: null }),
  );
  show(draft('waiting_documents'));
  await loaded('schema.xlsx', 'guide.pdf');
  expect(screen.getByRole('status')).toHaveTextContent('자료 준비 중2개 중 0개 분석 완료');
  expect(within(row('schema.xlsx')).getByText('대기 중')).toBeInTheDocument();
  expect(within(row('guide.pdf')).getByText('대기 중')).toBeInTheDocument();
  expect(screen.getByText(/창을 닫아도 준비는 계속됩니다/)).toBeInTheDocument();
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
});

test('preparing: each document shows its own progress, a reading one its pieces read', async () => {
  documents(
    doc('schema', 'schema.xlsx'),
    doc('guide', 'guide.pdf', { status: 'processing', stage: 'extract', extracted: 3 }),
  );
  show(draft('waiting_documents'));
  await loaded('schema.xlsx', 'guide.pdf');
  expect(await within(row('guide.pdf')).findByText('분석 중')).toBeInTheDocument();
  expect(row('guide.pdf')).toHaveTextContent('내용 읽기 3/10');
  expect(screen.queryByText('참고 문서')).not.toBeInTheDocument();
  expect(within(row('schema.xlsx')).getByText('분석 완료')).toBeInTheDocument();
  expect(screen.getByRole('status')).toHaveTextContent('2개 중 1개 분석 완료');
});

test('an upload under way is said with its share sent, a sent one as waiting', async () => {
  documents(
    doc('schema', 'schema.xlsx', { status: 'uploaded' }),
    doc('guide', 'guide.pdf', { status: 'uploaded' }),
  );
  show(draft('waiting_documents'), vi.fn(), [
    { documentId: 'schema', name: 'schema.xlsx', progress: 0.42 },
    { documentId: 'guide', name: 'guide.pdf', progress: 1 },
  ]);
  expect(await within(row('schema.xlsx')).findByText('올리는 중 42%')).toBeInTheDocument();
  expect(within(row('schema.xlsx')).getByRole('progressbar')).toHaveAttribute('value', '0.42');
  expect(within(row('guide.pdf')).getByText('대기 중')).toBeInTheDocument();
  // Closing would stop an upload: the note that preparing goes on waits until all are sent.
  expect(screen.queryByText(/창을 닫아도/)).not.toBeInTheDocument();
});

test('failed: the partly analysed document is named, with retry and leaving it out', async () => {
  const records = [
    doc('schema', 'schema.xlsx'),
    doc('guide', 'guide.pdf', { failed_batches: { '3': 'output cut' } }),
  ];
  vi.spyOn(documentsApi, 'get').mockImplementation(async (_p, id) =>
    records.find((record) => record.id === id)!,
  );
  const reanalyze = vi.spyOn(documentsApi, 'reanalyze').mockImplementation(async (_p, id) => {
    records[1] = doc(id, 'guide.pdf', { status: 'processing', stage: 'prepare' });
    return records[1];
  });
  vi.spyOn(contextApi, 'get').mockResolvedValue(
    draft('failed', { error: '일부만 분석한 문서는 설명 자료로 확정할 수 없습니다.' }),
  );
  const retry = vi.spyOn(contextApi, 'retry').mockResolvedValue(draft('waiting_documents'));
  show(draft('failed', { error: '일부만 분석한 문서는 설명 자료로 확정할 수 없습니다.' }));
  await loaded('schema.xlsx', 'guide.pdf');

  const alert = await screen.findByRole('alert');
  await waitFor(() =>
    expect(alert).toHaveTextContent(
      'guide.pdf 문서를 다시 분석하거나, 빼고 나머지 1개로 계속하세요.',
    ),
  );
  expect(screen.getByRole('status')).toHaveTextContent('자료를 준비하지 못했습니다');
  expect(within(row('guide.pdf')).getByText('일부만 분석됨')).toBeInTheDocument();
  expect(within(row('guide.pdf')).getByText('일부 내용을 읽지 못했습니다.')).toBeInTheDocument();
  expect(within(row('schema.xlsx')).getByText('분석 완료')).toBeInTheDocument();

  await userEvent.click(within(alert).getByRole('button', { name: '자료 준비 다시 시도' }));
  await waitFor(() => expect(retry).toHaveBeenCalledWith('p', 'context', 4));
  // Only the partial one is analysed again; the analysed schema is kept as it is.
  expect(reanalyze.mock.calls).toEqual([['p', 'guide']]);
  // Read again after the retry, it is said as being analysed.
  expect(await within(row('guide.pdf')).findByText('분석 중')).toBeInTheDocument();
});

test('leaving the failed document out prepares the rest as a new draft, nothing uploaded', async () => {
  documents(doc('schema', 'schema.xlsx'), doc('guide', 'guide.pdf', { status: 'failed' }));
  vi.spyOn(contextApi, 'get').mockResolvedValue(draft('failed'));
  const next = draft('waiting_documents', {
    id: 'context-2',
    materials: [{ document_id: 'schema', purpose: 'schema' }],
  });
  const create = vi.spyOn(contextApi, 'create').mockResolvedValue(next);
  const cancel = vi.spyOn(contextApi, 'cancel').mockResolvedValue(draft('cancelled'));
  const onReplace = show(draft('failed'));

  await userEvent.click(await screen.findByRole('button', { name: '이 문서 빼고 계속' }));
  await waitFor(() => expect(onReplace).toHaveBeenCalledWith('context-2'));
  expect(create.mock.calls[0][2]).toEqual([{ document_id: 'schema', purpose: 'schema' }]);
  expect(create.mock.calls[0][3]).toBe('source');
  expect(cancel).toHaveBeenCalledWith('p', 'context', 4);
  expect(within(row('guide.pdf')).getByText('분석 실패')).toBeInTheDocument();
});

test('the only document failing offers retry alone, and its own error is said', async () => {
  documents(doc('schema', 'schema.xlsx', { status: 'failed', error: '파일을 열 수 없습니다.' }));
  show(draft('failed', { materials: [{ document_id: 'schema', purpose: 'schema' }] }));
  const alert = await screen.findByRole('alert');
  await waitFor(() => expect(alert).toHaveTextContent('schema.xlsx 문서를 다시 분석해 주세요.'));
  expect(screen.getByText('파일을 열 수 없습니다.')).toBeInTheDocument();
  expect(within(alert).getByRole('button', { name: '자료 준비 다시 시도' })).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /빼고 계속/ })).not.toBeInTheDocument();
});

test('a failure no document explains says the draft’s own words, and can be retried', async () => {
  documents(doc('schema', 'schema.xlsx'), doc('guide', 'guide.pdf'));
  show(draft('failed', { error: '자료 준비 시간이 지났습니다. 다시 준비해 주세요.' }));
  const alert = await screen.findByRole('alert');
  expect(alert).toHaveTextContent('자료 준비 시간이 지났습니다. 다시 준비해 주세요.');
  expect(within(alert).getByRole('button', { name: '자료 준비 다시 시도' })).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /빼고 계속/ })).not.toBeInTheDocument();
});

test('ready: the heading says so and what comes next, every document analysed', async () => {
  documents(doc('schema', 'schema.xlsx'), doc('guide', 'guide.pdf'));
  show(draft('ready'));
  await loaded('schema.xlsx', 'guide.pdf');
  expect(await within(row('guide.pdf')).findByText('분석 완료')).toBeInTheDocument();
  expect(screen.getByRole('status')).toHaveTextContent('자료 준비 완료');
  expect(screen.getByText('데이터와 맞춰볼 준비가 됐습니다.')).toBeInTheDocument();
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  expect(screen.queryByText(/창을 닫아도/)).not.toBeInTheDocument();
});

test('stored document failures follow language changes without translating the filename', async () => {
  const error = '[job.deadline_passed] 작업 제한 시간이 지났습니다.';
  documents(doc('schema', '한글 설명.pdf', { status: 'failed', error }));
  try {
    await i18n.changeLanguage('en');
    show(draft('failed', { materials: [{ document_id: 'schema', purpose: 'schema' }] }));
    await loaded('한글 설명.pdf');
    expect(screen.getByText(i18n.t('common:job.deadlinePassed'))).toBeInTheDocument();
    expect(screen.queryByText(error)).not.toBeInTheDocument();
    await act(() => i18n.changeLanguage('ja'));
    expect(screen.getByText(i18n.t('common:job.deadlinePassed'))).toBeInTheDocument();
    expect(screen.getByText('한글 설명.pdf')).toBeInTheDocument();
  } finally {
    await act(() => i18n.changeLanguage('ko'));
  }
});

test('a stored preparation failure is localized even when all its documents are ready', async () => {
  documents(doc('schema', 'schema.xlsx'), doc('guide', 'guide.pdf'));
  try {
    await i18n.changeLanguage('ja');
    show(draft('failed', { error: '[job.start_failed] 작업을 시작하지 못했습니다.' }));
    await loaded('schema.xlsx', 'guide.pdf');
    expect(await screen.findByRole('alert')).toHaveTextContent(i18n.t('common:job.startFailed'));
  } finally {
    await act(() => i18n.changeLanguage('ko'));
  }
});
