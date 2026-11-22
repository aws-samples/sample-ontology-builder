import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, test, vi } from 'vitest';
import { projectGraphApi, type DocumentConnections as Read } from '../../lib/project-graph';
import { DocumentConnections } from './DocumentConnections';

const node = (id: string, label: string, kind = 'entity') => ({ id, kind, label });
const read: Read = {
  basis: { manifest: 'm', knowledge_version: 1 },
  document: { id: 'a', node: 'doc:a' },
  data: [
    {
      ...node('row', '계정 123456789'),
      description: '',
      via: [
        {
          own: node('a:1', '123456789'),
          relation: 'entity_identity',
          judgment: 'confirmed',
          basis: 'code',
          evidence: { segment: 0, quote: 'Account number: 123456789' },
        },
      ],
      documents: ['b'],
    },
  ],
  documents: [
    {
      document_id: 'b',
      name: 'b.pdf',
      node: 'doc:b',
      differs: true,
      reasons: [
        {
          kind: 'term',
          own: { ...node('a:t', '활성 사용자', 'statement'), text: '최근 7일 접속' },
          other: [{ ...node('b:t', '활성 사용자', 'statement'), text: '최근 30일 결제' }],
          wording: 'different',
        },
        { kind: 'shared_data', data: node('row', '계정 123456789'), other: [node('b:1', 'x')] },
      ],
    },
    {
      document_id: 'c',
      name: 'c.pdf',
      node: 'doc:c',
      differs: false,
      reasons: [
        {
          kind: 'namesake',
          own: node('a:team', '라이브운영팀'),
          other: [node('c:team', '라이브운영팀')],
          judgment: 'candidate',
        },
      ],
    },
  ],
};

afterEach(() => vi.restoreAllMocks());

const show = (onOpenDocument?: (id: string) => void) =>
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <DocumentConnections projectId="p" documentId="a" onOpenDocument={onOpenDocument} />
    </QueryClientProvider>,
  );

test('the documents a document is connected to, a term worded otherwise first with both wordings', async () => {
  vi.spyOn(projectGraphApi, 'documentConnections').mockResolvedValue(read);
  const open = vi.fn();
  show(open);
  const documents = await screen.findByRole('region', { name: /이어진 문서/ });
  const [first, second] = within(documents)
    .getAllByRole('listitem', { name: '' })
    .filter((item) => item.classList.contains('item'));
  expect(first).toHaveTextContent('b.pdf');
  expect(first).toHaveTextContent('정의가 다르게 적힘');
  expect(first).toHaveTextContent('최근 7일 접속');
  expect(first).toHaveTextContent('최근 30일 결제');
  expect(first).toHaveTextContent('같은 데이터: 계정 123456789');
  expect(second).toHaveTextContent('같은 이름: 라이브운영팀 · 같은 것인지 아직 모름');
  await userEvent.click(screen.getByRole('button', { name: 'b.pdf 열기' }));
  expect(open).toHaveBeenCalledWith('b');
  // The data its words were tied to, with those words and the others naming it.
  const data = screen.getByRole('region', { name: /이어진 데이터/ });
  expect(data).toHaveTextContent('데이터 행');
  expect(data).toHaveTextContent('이 문서의 “123456789”');
  expect(data).toHaveTextContent('Account number: 123456789');
  expect(data).toHaveTextContent('다른 문서 1건에도 나옴');
});

test('nothing connected says so', async () => {
  vi.spyOn(projectGraphApi, 'documentConnections').mockResolvedValueOnce({
    ...read,
    data: [],
    documents: [],
  });
  show();
  expect(
    await screen.findByText(/아직 이 문서와 이어진 데이터나 다른 문서가 없습니다/),
  ).toBeVisible();
});

test('documents listed only when they cannot be opened from here', async () => {
  vi.spyOn(projectGraphApi, 'documentConnections').mockResolvedValue(read);
  show();
  await screen.findByRole('region', { name: /이어진 문서/ });
  expect(screen.queryByRole('button', { name: 'b.pdf 열기' })).toBeNull();
});
