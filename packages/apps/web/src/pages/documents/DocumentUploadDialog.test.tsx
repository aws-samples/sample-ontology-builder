import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, test, vi } from 'vitest';
import { documentsApi, type DocumentRecord } from '../../lib/documents';
import { DocumentUploadDialog } from './DocumentUploadDialog';

const record = (id: string) =>
  ({
    id,
    project_id: 'p',
    name: 'same.txt',
    status: 'analyzed',
    stage: 'done',
    media_type: 'text/plain',
    size: 1,
    uploaded_by: 'u',
    uploaded_at: '2026-10-01T00:00:00Z',
    segments: 1,
    extracted: 1,
    analysis_version: 1,
    error: '',
  }) as DocumentRecord;
const show = () =>
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <DocumentUploadDialog projectId="p" open onClose={() => {}} />
    </QueryClientProvider>,
  );
afterEach(() => vi.restoreAllMocks());

test('same-name files keep distinct progress; retry only the failure using its original ticket', async () => {
  let id = 0;
  const tickets = vi
    .spyOn(documentsApi, 'tickets')
    .mockImplementation(async () => [{ document: record(`${++id}`), url: 'upload' }]);
  let fail = true;
  const send = vi
    .spyOn(documentsApi, 'send')
    .mockImplementation(async (ticket, _file, progress) => {
      progress(ticket.document.id === '1' ? 1 : 0.4);
      if (ticket.document.id === '2' && fail) {
        fail = false;
        throw new Error('Network unavailable');
      }
    });
  const complete = vi
    .spyOn(documentsApi, 'complete')
    .mockImplementation(async (_p, id) => record(id));
  vi.spyOn(documentsApi, 'get').mockImplementation(async (_p, id) => record(id));
  show();
  await userEvent.upload(screen.getByLabelText('올릴 문서'), [
    new File(['one'], 'same.txt'),
    new File(['two'], 'same.txt'),
  ]);
  expect(await screen.findByText('Network unavailable')).toBeVisible();
  const rows = within(screen.getByRole('list', { name: '올리는 중' })).getAllByRole('listitem');
  expect(rows).toHaveLength(2);
  expect(await within(rows[0]).findByText('분석 완료')).toBeVisible();
  await userEvent.click(within(rows[1]).getByRole('button', { name: '이 파일 다시 시도' }));
  expect(await within(rows[1]).findByText('분석 완료')).toBeVisible();
  expect(tickets).toHaveBeenCalledTimes(2);
  expect(send.mock.calls.map(([ticket]) => ticket.document.id)).toEqual(['1', '2', '2']);
  expect(complete.mock.calls.map(([, id]) => id)).toEqual(['1', '2']);
});

test('retrying analysis acceptance does not upload the successful file a second time', async () => {
  vi.spyOn(documentsApi, 'tickets').mockResolvedValue([{ document: record('1'), url: 'upload' }]);
  const send = vi.spyOn(documentsApi, 'send').mockResolvedValue();
  const complete = vi
    .spyOn(documentsApi, 'complete')
    .mockRejectedValueOnce(new Error('Acceptance unavailable'))
    .mockResolvedValue(record('1'));
  vi.spyOn(documentsApi, 'get').mockResolvedValue(record('1'));
  show();
  await userEvent.upload(screen.getByLabelText('올릴 문서'), new File(['one'], 'same.txt'));
  await screen.findByText('Acceptance unavailable');
  await userEvent.click(screen.getByRole('button', { name: '이 파일 다시 시도' }));
  expect(await screen.findByText('분석 완료')).toBeVisible();
  expect(send).toHaveBeenCalledTimes(1);
  expect(complete).toHaveBeenCalledTimes(2);
});
