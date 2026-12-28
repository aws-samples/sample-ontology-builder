import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { vi } from 'vitest';
import { fileApi, type FilePreview } from '../../lib/sources';
import { FileUploadDialog } from './FileUploadDialog';

function preview(file: File): FilePreview {
  const json = file.name.endsWith('.json');
  return {
    upload_id: `upload-${file.name}`,
    file_name: file.name,
    status: 'ready',
    format: json ? 'json' : 'csv',
    size: file.size,
    encoding: 'utf-8',
    delimiter: json ? '' : ',',
    error: '',
    tables: (json ? ['orders', 'orders_items'] : ['accounts']).map((name, index) => ({
      spec: {
        table_name: name,
        columns: [
          { name: json ? '_record_id' : 'id', type: 'string', source_name: 'id' },
          { name: 'amount', type: 'bigint', source_name: 'amount' },
        ],
      },
      rows: [['one', '4']],
      row_count: 1,
      parent_key: index ? 'parent' : null,
      json_input: json ? { table_key: index ? 'child' : 'parent', revision: 'revision' } : null,
    })),
  };
}

vi.mock('../../lib/sources', async (original) => {
  const actual = await original<typeof import('../../lib/sources')>();
  return {
    ...actual,
    fileApi: {
      ...actual.fileApi,
      upload: vi.fn(async (_project: string, file: File) => preview(file)),
      createSource: vi.fn(async () => ({ id: 'source-created' })),
    },
  };
});

function show() {
  const close = vi.fn();
  const saved = vi.fn();
  render(
    <QueryClientProvider client={new QueryClient()}>
      <FileUploadDialog projectId="project-one" open onClose={close} onSaved={saved} />
    </QueryClientProvider>,
  );
  return { close, saved };
}

test('mixed input files show all child tables and submit them to one source', async () => {
  const user = userEvent.setup();
  const { saved } = show();
  // Nothing chosen yet: the button waits, without counting no tables.
  expect(screen.getByRole('button', { name: '가져오기' })).toBeDisabled();
  fireEvent.drop(screen.getByText(/CSV, JSON, JSONL 또는 gzip/), {
    dataTransfer: { files: [new File(['[]'], 'orders.json'), new File(['id\n1'], 'accounts.csv')] },
  });
  await screen.findByText('파일 2개 · 가져올 준비 2개');
  expect(screen.getByText('orders에 연결된 하위 테이블')).toBeInTheDocument();
  const row = screen.getByRole('listitem', { name: 'orders.json' });
  await user.click(within(row).getAllByRole('button', { name: /컬럼 보기/ })[0]);
  const columns = screen.getByRole('dialog', { name: '컬럼 보기' });
  expect(within(columns).getByLabelText('_record_id 타입')).toBeDisabled();
  await user.selectOptions(within(columns).getByLabelText('amount 타입'), 'double');
  await user.click(within(columns).getByRole('button', { name: '닫기' }));
  expect(screen.queryByRole('dialog', { name: '컬럼 보기' })).not.toBeInTheDocument();
  expect(within(row).queryByRole('table')).not.toBeInTheDocument();
  await user.type(screen.getByLabelText('소스 이름'), 'Mixed files');
  await user.click(screen.getByRole('button', { name: '테이블 3개 가져오기' }));
  await waitFor(() => expect(saved).toHaveBeenCalledWith('source-created'));
  const call = vi.mocked(fileApi.createSource).mock.calls.at(-1)!;
  expect(call[0]).toBe('project-one');
  expect(call[2]).toHaveLength(3);
  expect(new Set(call[2].map((table) => table.upload_id)).size).toBe(2);
  expect(call[2].filter((table) => table.json_input)).toHaveLength(2);
  expect(call[2].find((table) => table.spec.table_name === 'orders')?.spec.columns[1].type).toBe(
    'double',
  );
});

test('default table names do not collide when two files have the same basename', async () => {
  show();
  fireEvent.drop(screen.getByText(/CSV, JSON, JSONL 또는 gzip/), {
    dataTransfer: { files: [new File(['[]'], 'orders.json'), new File(['[]'], 'orders.json')] },
  });
  await screen.findByText('파일 2개 · 가져올 준비 2개');
  const names = screen
    .getAllByRole('textbox')
    .map((input) => (input as HTMLInputElement).value)
    .filter(Boolean);
  expect(new Set(names).size).toBe(4);
});

test('closing the dialog aborts pending preview requests', async () => {
  const user = userEvent.setup();
  let signal: AbortSignal | undefined;
  vi.mocked(fileApi.upload).mockImplementationOnce(
    async (_project, _file, _progress, onStage, found) => {
      signal = found;
      onStage('preparing');
      return new Promise<FilePreview>((_resolve, reject) => {
        found.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')));
      });
    },
  );
  const { close } = show();
  fireEvent.drop(screen.getByText(/CSV, JSON, JSONL 또는 gzip/), {
    dataTransfer: { files: [new File(['[]'], 'pending.json')] },
  });
  await screen.findByText('전체 JSON 구조와 컬럼 타입을 확인하고 있습니다…');
  await user.click(screen.getByRole('button', { name: '취소' }));
  expect(signal?.aborted).toBe(true);
  expect(close).toHaveBeenCalled();
});
