import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import { afterEach, vi } from 'vitest';
import { documentsApi, type DocumentRecord } from '../../lib/documents';
import { AnalysisFlow } from './AnalysisFlow';
import { ContextDocumentColumn } from './ContextDocumentColumn';

afterEach(() => vi.restoreAllMocks());

test('the attached files precede the table inventory and show each document’s own state', async () => {
  const record = (id: string, change: Partial<DocumentRecord>): DocumentRecord => ({
    id,
    project_id: 'p',
    name: `${id}.xlsx`,
    media_type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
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
  });
  const docs = [
    record('명세', {}),
    record('용어', { status: 'processing', stage: 'extract', extracted: 3 }),
    record('가이드', { status: 'failed', error: '읽을 수 없습니다.' }),
  ];
  vi.spyOn(documentsApi, 'get').mockImplementation(async (_project, id) =>
    docs.find((d) => d.id === id)!,
  );
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <AnalysisFlow
        tables={['db.members']}
        run={undefined}
        files={[{ upload_id: 'members', file_name: 'members.jsonl', status: 'ready' }]}
        documents={
          <ContextDocumentColumn
            projectId="p"
            draft={{
              materials: docs.map((doc) => ({ document_id: doc.id, purpose: 'guide' })),
              material_refs: [],
            }}
          />
        }
      />
    </QueryClientProvider>,
  );
  const files = screen.getByRole('list', { name: /연결 설명 자료/ });
  await within(files).findByText('가이드.xlsx');
  const rows = within(files).getAllByRole('listitem');
  expect(rows).toHaveLength(3);
  expect(rows[0]).toHaveTextContent('명세.xlsx분석 완료');
  expect(rows[1]).toHaveTextContent('용어.xlsx내용 읽기 3/10');
  expect(rows[2]).toHaveTextContent('가이드.xlsx분석 실패');
  expect(rows[2]).toHaveAttribute('data-failed', 'true');
  expect(document.querySelector('.analysis-flow-attachments')?.firstElementChild).toHaveAttribute(
    'data-column',
    'documents',
  );
  expect(document.querySelector('.analysis-flow-attachments')?.children[1]).toHaveAttribute(
    'data-column',
    'files',
  );
  expect(within(screen.getByRole('list', { name: '목록' })).getAllByRole('listitem')).toHaveLength(
    1,
  );
});
