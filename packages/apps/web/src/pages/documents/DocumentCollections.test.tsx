import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, test, vi } from 'vitest';
import { unzipSync, strFromU8 } from 'fflate';
import {
  collectionApi,
  folderArchive,
  type CollectionImport,
  type CollectionView,
  type DocumentCollection,
} from '../../lib/document-collections';
import { DocumentCollections } from './DocumentCollections';

const item = {
  id: 'i',
  collection_id: 'c',
  version: 2,
  phase: 'ready',
  total: 1,
  completed: 0,
  failed: 0,
  unchanged: 0,
  error: '',
  warnings: [],
  change_ids: [],
} as CollectionImport;
const collection = {
  id: 'c',
  name: 'Guides',
  active_import: '',
  pending_import: 'i',
  documents: 0,
  import: item,
} as DocumentCollection;
const view: CollectionView = {
  collection,
  import: item,
  items: [],
  total: 0,
  products: [],
  tables: [],
  counts: { new: 1, changed: 0, unchanged: 0 },
  missing: [{ path: 'old.md', document_id: 'old' }],
  warnings: [],
  skipped_count: 3,
};
afterEach(() => vi.restoreAllMocks());
function show() {
  vi.spyOn(collectionApi, 'list').mockResolvedValue({ collections: [collection] });
  vi.spyOn(collectionApi, 'read').mockResolvedValue(view);
  return render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <DocumentCollections projectId="p" canEdit />
    </QueryClientProvider>,
  );
}

test('preview never starts analysis automatically, and missing files are kept unless selected', async () => {
  const analyze = vi
    .spyOn(collectionApi, 'analyze')
    .mockResolvedValue({ ...item, phase: 'analyzing' });
  show();
  await userEvent.click(await screen.findByRole('button', { name: /Guides/ }));
  expect(await screen.findByRole('button', { name: '확인하고 분석 시작' })).toBeVisible();
  expect(analyze).not.toHaveBeenCalled();
  await userEvent.click(screen.getByText('이번 묶음에 없는 자료 1개'));
  expect(screen.getByRole('checkbox', { name: 'old.md' })).not.toBeChecked();
  await userEvent.click(screen.getByRole('button', { name: '확인하고 분석 시작' }));
  expect(analyze).toHaveBeenCalledWith('p', item, []);
});

test('reviewed exclusions are passed separately from the source files', async () => {
  const analyze = vi
    .spyOn(collectionApi, 'analyze')
    .mockResolvedValue({ ...item, phase: 'analyzing' });
  show();
  await userEvent.click(await screen.findByRole('button', { name: /Guides/ }));
  await userEvent.click(await screen.findByText('이번 묶음에 없는 자료 1개'));
  await userEvent.click(screen.getByRole('checkbox', { name: 'old.md' }));
  await userEvent.click(screen.getByRole('button', { name: '확인하고 분석 시작' }));
  expect(analyze).toHaveBeenCalledWith('p', item, ['old.md']);
});

test('a browser folder keeps distinct relative paths even when names match', async () => {
  const file = (path: string, text: string) => {
    const file = new File([text], 'overview.md');
    Object.defineProperty(file, 'webkitRelativePath', { value: path });
    Object.defineProperty(file, 'arrayBuffer', {
      value: async () => new TextEncoder().encode(text).buffer,
    });
    return file;
  };
  const packed = await folderArchive(
    [file('docs/admin/overview.md', 'Admin'), file('docs/dev/overview.md', 'Developer')],
    () => {},
  );
  const bytes = await new Promise<ArrayBuffer>((resolve) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result as ArrayBuffer);
    reader.readAsArrayBuffer(packed);
  });
  const entries = unzipSync(new Uint8Array(bytes));
  expect(Object.keys(entries)).toEqual(['docs/admin/overview.md', 'docs/dev/overview.md']);
  expect(strFromU8(entries['docs/dev/overview.md'])).toBe('Developer');
});

test('conflicting proposals expose their source dates before any review submission', async () => {
  vi.spyOn(collectionApi, 'proposals').mockResolvedValue({
    total: 1,
    items: [
      {
        id: 'g',
        name: 'profile',
        product: 'Enrollment',
        kind: 'term',
        conflict: true,
        alternatives: [
          {
            id: 'a',
            value: { term: 'Profile', meaning: 'First definition' },
            evidence: ['document:a#segment-0'],
            sources: [
              {
                document_id: 'a',
                path: 'old/profile.md',
                modified: '2025-01-01',
                source_url: '',
                api_version: '',
              },
            ],
          },
          {
            id: 'b',
            value: { term: 'Profile', meaning: 'New definition' },
            evidence: ['document:b#segment-0'],
            sources: [
              {
                document_id: 'b',
                path: 'new/profile.md',
                modified: '2026-01-01',
                source_url: '',
                api_version: '',
              },
            ],
          },
        ],
      },
    ],
  });
  const propose = vi.spyOn(collectionApi, 'propose').mockResolvedValue({ change_ids: ['change'] });
  show();
  vi.mocked(collectionApi.read).mockResolvedValue({
    ...view,
    import: { ...item, phase: 'review' },
  });
  await userEvent.click(await screen.findByRole('button', { name: /Guides/ }));
  await userEvent.click(await screen.findByRole('button', { name: '지식 제안' }));
  expect(await screen.findByText('old/profile.md · 2025-01-01')).toBeVisible();
  expect(screen.getByText('new/profile.md · 2026-01-01')).toBeVisible();
  expect(propose).not.toHaveBeenCalled();
  const option = screen.getByText('New definition').closest('label')!;
  await userEvent.click(within(option).getByRole('checkbox'));
  await userEvent.click(screen.getByRole('button', { name: '선택한 1개 검토에 추가' }));
  expect(propose).toHaveBeenCalledWith('p', expect.objectContaining({ id: 'i' }), { g: 'b' });
});
