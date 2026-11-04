import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { vi } from 'vitest';
import type { CsvPreview } from '../../lib/sources';
import { CsvUploadDialog, TableEditor } from './CsvUploadDialog';

test('comma amounts suggest checking the original without converting values or types', () => {
  const changed = vi.fn();
  render(
    <TableEditor
      preview={{ delimiter: ',', rows: [['1,100'], ['200']] }}
      spec={{
        table_name: 'amounts',
        columns: [{ name: 'amount', source_name: '금액', type: 'string' }],
      }}
      onChange={changed}
    />,
  );
  expect(screen.getByRole('note')).toHaveTextContent('천 단위 구분자인지 확인');
  expect(screen.getByRole('combobox')).toHaveValue('string');
  expect(changed).not.toHaveBeenCalled();
});

vi.mock('../../lib/sources', async (original) => {
  const actual = await original<typeof import('../../lib/sources')>();
  const preview = (file: File): CsvPreview => ({
    upload_id: `u-${file.name}`,
    file_name: file.name,
    size: file.size,
    encoding: 'utf-8',
    delimiter: ',',
    spec: {
      table_name: file.name.replace('.csv', ''),
      columns: [
        { name: 'id', type: 'bigint', source_name: 'id' },
        { name: 'name', type: 'string', source_name: 'name' },
        { name: 'day', type: 'date', source_name: 'day' },
      ],
    },
    rows: [['1', 'a', '2026-09-01']],
  });
  return {
    ...actual,
    csvApi: { ...actual.csvApi, upload: vi.fn(async (_p: string, file: File) => preview(file)) },
  };
});

test('files stay compact while columns are edited in a separate dialog', async () => {
  const user = userEvent.setup();
  render(
    <QueryClientProvider client={new QueryClient()}>
      <CsvUploadDialog projectId="p1" open onClose={() => {}} />
    </QueryClientProvider>,
  );
  const drop = screen.getByText('CSV 파일을 끌어 놓거나 눌러서 고르세요 (여러 개 가능)');
  const files = ['ad_campaigns.csv', 'events.csv'].map((n) => new File(['id\n1'], n));
  fireEvent.drop(drop, { dataTransfer: { files } });

  expect(await screen.findByText('파일 2개 · 가져올 준비 2개')).toBeInTheDocument();
  const row = screen.getByRole('listitem', { name: 'ad_campaigns.csv' });
  expect(within(row).getByText(/컬럼 3/)).toBeInTheDocument();
  expect(within(row).getByLabelText('ad_campaigns.csv의 테이블 이름')).toHaveValue('ad_campaigns');
  // Columns never expand inside the upload list.
  expect(within(row).queryByRole('table')).toBeNull();
  await user.click(within(row).getByRole('button', { name: /컬럼 보기/ }));
  const columns = screen.getByRole('dialog', { name: '컬럼 보기' });
  expect(within(columns).getByRole('table')).toBeInTheDocument();
  expect(within(columns).getByText(/컬럼 3 · 문자열 1 · 정수 1 · 날짜 1/)).toBeInTheDocument();
  expect(within(columns).getByLabelText('day 타입')).toHaveValue('date');
  await user.selectOptions(within(columns).getByLabelText('day 타입'), 'timestamp');
  await user.click(within(columns).getByRole('button', { name: '확인' }));
  expect(screen.queryByRole('dialog', { name: '컬럼 보기' })).not.toBeInTheDocument();
  await user.click(within(row).getByRole('button', { name: /컬럼 보기/ }));
  expect(screen.getByLabelText('day 타입')).toHaveValue('timestamp');
  await user.click(screen.getByRole('button', { name: '확인' }));
  expect(screen.getByRole('button', { name: '테이블 2개 가져오기' })).toBeDisabled();
});
