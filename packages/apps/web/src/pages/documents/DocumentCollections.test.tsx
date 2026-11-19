import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, test, vi } from 'vitest';
import i18n from '../../i18n';
import { putFile } from '../../lib/api';
import {
  MAX_FILE_BYTES,
  collectionApi,
  pickFolder,
  type CollectionImport,
  type CollectionView,
  type DocumentCollection,
  type BundleProposal,
} from '../../lib/document-collections';
import { waitUntil } from '../../test-wait';
import { AddDocumentDialog, LibraryDocumentDialog } from './DocumentLibraryDialogs';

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
  tables: [],
  counts: { new: 1, changed: 0, unchanged: 0 },
  missing: [{ path: 'old.md', document_id: 'old' }],
  warnings: [],
  skipped_count: 3,
};
afterEach(() => vi.restoreAllMocks());
function show(readView: CollectionView = view) {
  vi.spyOn(collectionApi, 'list').mockResolvedValue({ collections: [collection] });
  vi.spyOn(collectionApi, 'read').mockResolvedValue(readView);
  return render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <LibraryDocumentDialog
        projectId="p"
        entry={{ kind: 'folder', id: collection.id, name: collection.name, collection }}
        canEdit
        onClose={() => {}}
      />
    </QueryClientProvider>,
  );
}

test('saved collection failures follow language changes and retain source warnings', async () => {
  const error = '[job.deadline_passed] 작업 제한 시간이 지났습니다.';
  const warning = '원문에 기록된 한국어 주의사항';
  try {
    await i18n.changeLanguage('en');
    show({ ...view, import: { ...item, error }, warnings: [warning] });
    expect(await screen.findByText(i18n.t('common:job.deadlinePassed'))).toBeInTheDocument();
    expect(screen.getByText(warning)).toBeInTheDocument();
    await act(() => i18n.changeLanguage('ja'));
    expect(screen.getByText(i18n.t('common:job.deadlinePassed'))).toBeInTheDocument();
    expect(screen.getByText(warning)).toBeInTheDocument();
    expect(screen.queryByText(error)).not.toBeInTheDocument();
  } finally {
    await act(() => i18n.changeLanguage('ko'));
  }
});

test('preview never starts analysis automatically, and missing files are kept unless selected', async () => {
  const analyze = vi
    .spyOn(collectionApi, 'analyze')
    .mockResolvedValue({ ...item, phase: 'analyzing' });
  show();
  expect(await screen.findByRole('button', { name: '확인하고 분석 시작' })).toBeVisible();
  expect(analyze).not.toHaveBeenCalled();
  await userEvent.click(screen.getByText('이번 묶음에 없는 자료 1개'));
  expect(screen.getByRole('checkbox', { name: 'old.md' })).not.toBeChecked();
  await userEvent.click(screen.getByRole('button', { name: '확인하고 분석 시작' }));
  expect(analyze).toHaveBeenCalledWith('p', item, []);
});

test('the run reads as a strip, its facts kept on the tabs that do not carry them', async () => {
  show();
  vi.mocked(collectionApi.read).mockImplementation(async (_p, _id, options) =>
    options?.part === 'documents' ? view : { ...view, counts: undefined, skipped_count: undefined },
  );
  const facts = () =>
    Object.fromEntries(
      [...document.querySelectorAll('.analysis-facts > div')].map((fact) => [
        fact.querySelector('dt')!.textContent,
        fact.querySelector('dd')!.textContent,
      ]),
    );
  await screen.findByText('새 자료');
  expect(facts()).toEqual({
    자료: '0 / 1',
    실패: '0',
    '새 자료': '1',
    변경: '0',
    동일: '0',
    제외: '3',
  });
  expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '0');
  await userEvent.click(screen.getByRole('tab', { name: '묶음 요약' }));
  expect(screen.getByRole('tab', { name: '묶음 요약' })).toHaveAttribute('aria-selected', 'true');
  expect(await screen.findByText('묶음 분석이 완료되면 사용할 수 있습니다.')).toBeVisible();
  expect(facts()['새 자료']).toBe('1');
});

test('reviewed exclusions are passed separately from the source files', async () => {
  const analyze = vi
    .spyOn(collectionApi, 'analyze')
    .mockResolvedValue({ ...item, phase: 'analyzing' });
  show();
  await userEvent.click(await screen.findByText('이번 묶음에 없는 자료 1개'));
  await userEvent.click(screen.getByRole('checkbox', { name: 'old.md' }));
  await userEvent.click(screen.getByRole('button', { name: '확인하고 분석 시작' }));
  expect(analyze).toHaveBeenCalledWith('p', item, ['old.md']);
});

const picked = (path: string, size = 4) => {
  const file = new File(['text'], path.split('/').pop()!);
  Object.defineProperty(file, 'webkitRelativePath', { value: path });
  Object.defineProperty(file, 'size', { value: size });
  return file;
};

test('a folder keeps distinct paths, and archives or files over 500 MB are said, not sent', () => {
  const { picked: files, skipped } = pickFolder([
    picked('docs/a/overview.md'),
    picked('docs/b/overview.md'),
    picked('docs/.DS_Store'),
    picked('docs/bundle.zip'),
    picked('docs/video.pdf', MAX_FILE_BYTES + 1),
  ]);
  expect(files.map((f) => f.inFolder)).toEqual([
    'a/overview.md',
    'b/overview.md',
    'bundle.zip',
    'video.pdf',
  ]);
  expect(files[0].path).toBe('docs/a/overview.md');
  expect(skipped).toEqual([
    { path: 'bundle.zip', reason: 'archive' },
    { path: 'video.pdf', reason: 'too_large' },
  ]);
});

vi.mock('../../lib/api', async (original) => ({
  ...(await original<typeof import('../../lib/api')>()),
  putFile: vi.fn(async () => undefined),
}));

test('each file of a folder is uploaded to its own link, then the import is prepared', async () => {
  vi.spyOn(collectionApi, 'list').mockResolvedValue({ collections: [] });
  const create = vi.spyOn(collectionApi, 'create').mockResolvedValue({
    collection,
    import: { ...item, phase: 'uploaded' },
    uploads: 2,
    skipped: [{ path: 'bundle.zip', reason: 'archive' }],
  });
  vi.spyOn(collectionApi, 'uploads').mockResolvedValue({
    total: 2,
    links: [
      { path: 'a/overview.md', size: 4, url: 'https://upload/0' },
      { path: 'b/overview.md', size: 4, url: 'https://upload/1' },
    ],
  });
  vi.spyOn(collectionApi, 'read').mockResolvedValue({
    ...view,
    import: { ...item, phase: 'uploaded' },
  });
  const prepare = vi
    .spyOn(collectionApi, 'prepare')
    .mockResolvedValue({ ...item, phase: 'preparing' });
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <AddDocumentDialog projectId="p" onClose={() => {}} />
    </QueryClientProvider>,
  );
  await userEvent.click(await screen.findByRole('button', { name: /^폴더/ }));
  expect(screen.queryByText(/ZIP/)).not.toBeInTheDocument();
  await userEvent.upload(screen.getByLabelText('폴더 선택'), [
    picked('docs/a/overview.md'),
    picked('docs/b/overview.md'),
    picked('docs/bundle.zip'),
  ]);
  expect(screen.getByText('올리지 않는 파일 1개')).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '구성 확인하기' }));
  await waitUntil(() => expect(prepare).toHaveBeenCalled());
  expect(create.mock.calls[0][2].map((f) => f.path)).toEqual([
    'docs/a/overview.md',
    'docs/b/overview.md',
    'docs/bundle.zip',
  ]);
  expect(vi.mocked(putFile).mock.calls.map((call) => call[0])).toEqual([
    'https://upload/0',
    'https://upload/1',
  ]);
});

test('conflicting proposals show the paths they come from before any review submission', async () => {
  vi.spyOn(collectionApi, 'proposals').mockResolvedValue({
    total: 1,
    items: [
      {
        id: 'g',
        name: 'profile',
        kind: 'term',
        conflict: true,
        alternatives: [
          {
            id: 'a',
            value: { term: 'Profile', meaning: 'First definition' },
            evidence: ['document:a#segment-0'],
            sources: [{ document_id: 'a', path: 'old/profile.md' }],
          },
          {
            id: 'b',
            value: { term: 'Profile', meaning: 'New definition' },
            evidence: ['document:b#segment-0'],
            sources: [{ document_id: 'b', path: 'new/profile.md' }],
          },
        ],
      },
    ],
  });
  const propose = vi.spyOn(collectionApi, 'propose').mockResolvedValue({ change_ids: ['change'] });
  show();
  vi.mocked(collectionApi.read).mockResolvedValue({
    ...view,
    collection: { ...collection, active_import: 'i' },
    import: { ...item, phase: 'review' },
  });
  await userEvent.click(await screen.findByRole('tab', { name: '판단할 사항' }));
  expect(await screen.findByText('old/profile.md')).toBeVisible();
  expect(screen.getByText('new/profile.md')).toBeVisible();
  expect(propose).not.toHaveBeenCalled();
  const option = screen.getByText('New definition').closest('label')!;
  await userEvent.click(within(option).getByRole('checkbox'));
  await userEvent.click(screen.getByRole('button', { name: '선택한 1개 검토에 추가' }));
  expect(propose).toHaveBeenCalledWith(
    'p',
    expect.objectContaining({ id: 'i' }),
    { g: 'b' },
    undefined,
  );
});

test('a relation includes its visible prerequisites and removing it removes automatic selections', async () => {
  const token = 'a'.repeat(64);
  vi.spyOn(collectionApi, 'proposals').mockResolvedValue({
    total: 1,
    review_token: token,
    import: { ...item, phase: 'review' },
    items: [
      {
        id: 'r',
        name: 'works_for',
        kind: 'relation',
        conflict: false,
        alternatives: [
          {
            id: 'rel',
            value: { label: '고용 관계' },
            evidence: [],
            state: 'new',
            source_count: 2,
            original_families: 1,
            unclassified_sources: 0,
            requires: [
              {
                group_id: 'p',
                name: 'Person',
                alternatives: [
                  {
                    id: 'person',
                    state: 'new',
                    value: { description: '사람의 정의' },
                  },
                ],
              },
            ],
          },
        ],
      },
    ],
  });
  const propose = vi.spyOn(collectionApi, 'propose').mockResolvedValue({ change_ids: ['unit'] });
  show();
  vi.mocked(collectionApi.read).mockResolvedValue({
    ...view,
    collection: { ...collection, active_import: 'i' },
    import: { ...item, phase: 'review' },
  });
  await userEvent.click(await screen.findByRole('tab', { name: '판단할 사항' }));
  const relationship = await screen.findByRole('checkbox', { name: /고용 관계/ });
  await userEvent.click(relationship);
  expect(screen.getByLabelText('Person의 정의 선택')).toHaveValue('person');
  expect(screen.getByText('자료 2개 · 확인된 원본 계열 1개 · 미분류 0개')).toBeVisible();
  await userEvent.click(relationship);
  expect(screen.getByRole('button', { name: '선택한 0개 검토에 추가' })).toBeDisabled();
  await userEvent.click(relationship);
  await userEvent.click(screen.getByRole('button', { name: '선택한 2개 검토에 추가' }));
  expect(propose).toHaveBeenCalledWith('p', expect.anything(), { r: 'rel', p: 'person' }, token);
});

async function showSharedRelations(
  combinations?: BundleProposal['alternatives'][number]['combinations'],
) {
  vi.spyOn(collectionApi, 'proposals').mockResolvedValue({
    total: 2,
    review_token: 'a'.repeat(64),
    import: { ...item, phase: 'review' },
    items: ['A', 'B'].map((name) => ({
      id: name,
      name,
      kind: 'relation',
      conflict: false,
      alternatives: [
        {
          id: name,
          value: { label: `관계 ${name}` },
          evidence: [],
          state: 'choose',
          combinations: name === 'A' ? combinations : [],
          requires: [
            {
              group_id: 'p',
              name: 'Person',
              alternatives: [
                { id: 'employee', state: 'new', value: { description: '직원' } },
                { id: 'customer', state: 'new', value: { description: '고객' } },
              ],
            },
          ],
        },
      ],
    })),
  });
  const propose = vi.spyOn(collectionApi, 'propose').mockResolvedValue({ change_ids: ['unit'] });
  show();
  vi.mocked(collectionApi.read).mockResolvedValue({
    ...view,
    collection: { ...collection, active_import: 'i' },
    import: { ...item, phase: 'review' },
  });
  await userEvent.click(await screen.findByRole('tab', { name: '판단할 사항' }));
  await screen.findByRole('checkbox', { name: /관계 A/ });
  return propose;
}

test.each([false, true])(
  'removing one relation preserves a shared prerequisite (both selected first: %s)',
  async (bothFirst) => {
    const propose = await showSharedRelations();
    const a = screen.getByRole('checkbox', { name: /관계 A/ });
    const b = screen.getByRole('checkbox', { name: /관계 B/ });
    await userEvent.click(a);
    if (bothFirst) await userEvent.click(b);
    await userEvent.selectOptions(screen.getAllByLabelText('Person의 정의 선택')[0], 'employee');
    if (!bothFirst) await userEvent.click(b);
    expect(screen.getAllByLabelText('Person의 정의 선택')[1]).toHaveValue('employee');
    await userEvent.click(a);
    expect(b).toBeChecked();
    expect(screen.getAllByLabelText('Person의 정의 선택')[1]).toHaveValue('employee');
    await userEvent.click(screen.getByRole('button', { name: '선택한 2개 검토에 추가' }));
    expect(propose).toHaveBeenCalledWith(
      'p',
      expect.anything(),
      { B: 'B', p: 'employee' },
      'a'.repeat(64),
    );
  },
);

test.each(['pending', 'rejected'] as const)(
  'a %s prerequisite combination is visible and cannot be resent, while another choice can',
  async (state) => {
    const propose = await showSharedRelations([{ selection: { p: 'employee' }, state }]);
    const status = state === 'pending' ? '검토 중' : '제외 기억 적용';
    expect(screen.getByText(`직원: ${status}`)).toBeVisible();
    await userEvent.click(screen.getByRole('checkbox', { name: /관계 A/ }));
    expect(screen.getByRole('button', { name: '선택한 1개 검토에 추가' })).toBeDisabled();
    await userEvent.selectOptions(screen.getAllByLabelText('Person의 정의 선택')[0], 'employee');
    expect(screen.getByRole('button', { name: '선택한 2개 검토에 추가' })).toBeDisabled();
    expect(screen.getByRole('checkbox', { name: /관계 A/ })).toHaveAccessibleName(
      new RegExp(status),
    );
    await userEvent.selectOptions(screen.getAllByLabelText('Person의 정의 선택')[0], 'customer');
    await userEvent.click(screen.getByRole('button', { name: '선택한 2개 검토에 추가' }));
    expect(propose).toHaveBeenCalledWith(
      'p',
      expect.anything(),
      { A: 'A', p: 'customer' },
      'a'.repeat(64),
    );
  },
);

test('an import stopped at its model cost cap says so in the reader language', async () => {
  const stopped = {
    ...item,
    phase: 'review',
    stopped: '[job.budget_reached] cap words',
  } as CollectionImport;
  vi.spyOn(collectionApi, 'list').mockResolvedValue({
    collections: [{ ...collection, import: stopped }],
  });
  vi.spyOn(collectionApi, 'read').mockResolvedValue({ ...view, import: stopped });
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <LibraryDocumentDialog
        projectId="p"
        entry={{ kind: 'folder', id: collection.id, name: collection.name, collection }}
        canEdit
        onClose={() => {}}
      />
    </QueryClientProvider>,
  );
  expect(await screen.findByText(/모델 비용이 상한에 닿아/)).toBeVisible();
});
