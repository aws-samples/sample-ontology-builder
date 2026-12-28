import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, vi } from 'vitest';
import {
  collectionApi,
  type CollectionImport,
  type DocumentCollection,
} from '../../lib/document-collections';
import type { DocumentAnalysis, DocumentRecord, Segment } from '../../lib/documents';
import { webApi, type WebSource } from '../../lib/web-sources';
import { DocumentViewer } from './DocumentViewer';
import { DocumentsView } from './DocumentsView';
import { sideKnowledge, knowledgePage } from '../../test-knowledge';
import { waitUntil } from '../../test-wait';

const text = '아스트라리 나이트메어 운영은 라이브운영팀이 맡는다.';
const record = (id: string, status: DocumentRecord['status'], at: string): DocumentRecord => ({
  id,
  project_id: 'p1',
  name: 'memo.md',
  media_type: 'text/markdown',
  connection_material: false,
  size: 1200,
  uploaded_by: 'alice',
  uploaded_at: at,
  status,
  stage: status === 'analyzed' ? 'done' : 'extract',
  segments: 1,
  extracted: status === 'analyzed' ? 1 : 0,
  analysis_version: status === 'analyzed' ? 1 : null,
  error: status === 'failed' ? '추출 결과를 읽지 못했습니다' : '',
});
const segment: Segment = {
  index: 0,
  kind: 'section',
  page: null,
  start_s: null,
  end_s: null,
  title: '개요',
  text,
  blocks: [],
  image_key: null,
};
// The second page holds nothing the analysis read; the first holds it all.
const pages: Segment[] = [
  segment,
  { ...segment, index: 1, title: '부록', text: '부록에는 참고 자료만 있다.' },
];
const evidence = (quote: string) => ({
  segment: 0,
  quote,
  start: text.indexOf(quote),
  end: text.indexOf(quote) + quote.length,
  box: null,
});
const analysis: DocumentAnalysis = {
  document_id: 'd-new',
  version: 1,
  created_at: '2026-09-24T00:00:00Z',
  model: 'claude',
  prompt_version: 'documents-extract-2',
  knowledge_version: 14,
  summary: '라이브 운영 계획',
  entities: [
    {
      id: 'e1',
      name: '아스트라리 나이트메어',
      aliases: [],
      concept: 'game',
      proposed_concept: false,
      attributes: [],
      mentions: [evidence('아스트라리 나이트메어')],
      link: {
        iri: 'urn:knoria:p1:entity/game/PC_ASTRARI',
        by: 'key',
        reason: 'game_id 값 PC_ASTRARI',
        model_read: true,
        candidates: [],
      },
    },
    {
      id: 'e2',
      name: '라이브운영팀',
      aliases: [],
      concept: 'team',
      proposed_concept: true,
      attributes: [],
      mentions: [evidence('라이브운영팀')],
      link: { iri: null, by: 'document', reason: '', model_read: false, candidates: [] },
    },
  ],
  relations: [
    {
      id: 'r1',
      subject: 'e2',
      predicate: 'operates',
      proposed_predicate: true,
      label: '운영한다',
      object: 'e1',
      evidence: evidence('운영은 라이브운영팀이 맡는다'),
    },
  ],
  statements: [],
  class_proposals: [
    { name: 'team', label: '팀', description: '조직 단위', evidence: [evidence('라이브운영팀')] },
  ],
  relation_proposals: [],
  rejected: [],
};

afterEach(() => vi.unstubAllGlobals());

function renderDocuments(
  served?: (url: string, init?: RequestInit) => Response | Promise<Response> | null | undefined,
) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const answered = served?.(url, init);
      if (answered) return answered;
      const side = sideKnowledge(url);
      if (side) return side;
      if (url.split('?')[0].endsWith('/documents'))
        return Response.json({
          documents: [
            record('d-new', 'analyzed', '2026-09-24T09:00:00Z'),
            record('d-old', 'failed', '2026-09-24T08:00:00Z'),
          ],
        });
      if (url.endsWith('/documents/d-new'))
        return Response.json(record('d-new', 'analyzed', '2026-09-24T09:00:00Z'));
      if (url.endsWith('/documents/d-old'))
        return Response.json(record('d-old', 'failed', '2026-09-24T08:00:00Z'));
      if (url.includes('/documents/d-new/segments')) {
        const start = Number(new URL(url, 'http://x').searchParams.get('start'));
        return Response.json({ segments: [pages[start]], total: pages.length });
      }
      if (url.endsWith('/documents/d-new/outline')) {
        return Response.json({
          document_id: 'd-new',
          analysis_version: 1,
          items: pages.map((p) => ({
            index: p.index,
            kind: p.kind,
            page: p.page,
            start_s: null,
            end_s: null,
            title: p.title,
            has_image: false,
            summary: '',
            evidence: p.index === 0 ? 3 : 0,
          })),
        });
      }
      if (url.endsWith('/documents/d-new/analysis')) return Response.json(analysis);
      if (url.endsWith('/knowledge/changes?status=pending')) {
        return Response.json({
          changes: [
            {
              id: 'c1',
              title: "문서 'memo.md'에서 제안",
              changes: [{ kind: 'concept.add', name: 'team', label: '팀', synonyms: [] }],
              status: 'pending',
              author: 'alice',
              created_at: '2026-09-24T09:00:00Z',
              base_version: 14,
              applied_version: null,
              decided_by: null,
              origin: 'document:d-new',
            },
          ],
        });
      }
      if (url.endsWith('/knowledge/pages')) {
        return knowledgePage({
          version: { version: 14 },
          snapshot: {
            version: 14,
            tables: [],
            metrics: [],
            concepts: [{ name: 'game', label: '게임' }],
          },
        });
      }
      // A source's window opens its knowledge graph (SourceKnowledgeView): none read yet.
      if (url.split('?')[0].endsWith('/knowledge/source-graph')) {
        return Response.json({
          graph_revision: 'r0',
          canonical_version: null,
          has_usable_knowledge: false,
          indexed: { documents: 0, nodes: 0, edges: 0 },
          source_revisions: [],
          nodes: [],
          edges: [],
          next: null,
        });
      }
      return Response.json({});
    }),
  );
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DocumentsView projectId="p1" canEdit />
    </QueryClientProvider>,
  );
}

test('uploads with the same filename remain separate and can each be opened', async () => {
  renderDocuments();
  const rows = await screen.findAllByRole('button', { name: /memo\.md/ });
  expect(rows).toHaveLength(2);
  expect(rows[0]).toHaveTextContent('분석 완료');
  expect(rows[1]).toHaveTextContent('분석 실패');
  await userEvent.click(rows[1]);
  // Said as a sentence, not set as code.
  expect(within(await screen.findByRole('alert')).getByRole('paragraph')).toHaveTextContent(
    '추출 결과를 읽지 못했습니다',
  );
  await userEvent.click(rows[0]);
  expect(await screen.findByRole('complementary', { name: '분석 결과' })).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /이전 기록/ })).not.toBeInTheDocument();
});

test('a legacy schema summary is explained once without implying empty instance extraction failed', async () => {
  renderDocuments((url) =>
    url.endsWith('/documents/d-new/analysis')
      ? Response.json({
          ...analysis,
          model: 'source-context-1',
          summary: Array(8).fill('스키마 설명 자료').join('\n\n'),
          entities: [],
          relations: [],
          statements: [],
          class_proposals: [],
          relation_proposals: [],
        })
      : null,
  );
  await userEvent.click((await screen.findAllByRole('button', { name: /memo\.md/ }))[0]);
  expect(await screen.findByText(/DB 연결을 설명하는 스키마 문서입니다/)).toBeInTheDocument();
  expect(screen.queryByText(/스키마 설명 자료 스키마 설명 자료/)).not.toBeInTheDocument();
  expect(screen.queryByText('데이터와 이어진 개체')).not.toBeInTheDocument();
});

test('document overview shows schema coverage, reading issues and clickable grounded findings', async () => {
  renderDocuments((url) =>
    url.endsWith('/documents/d-new/analysis')
      ? Response.json({
          ...analysis,
          entities: [],
          relations: [],
          class_proposals: [],
          relation_proposals: [],
          overview: {
            document_type: '데이터 명세',
            purpose: '운영 데이터의 구조를 설명합니다.',
            topics: ['운영'],
            schema_tables: 2,
            schema_fields: 4,
            schema_names: ['게임', '운영팀'],
            findings: [
              { text: '운영 담당은 라이브운영팀이다.', evidence: [evidence('라이브운영팀이')] },
            ],
            method: 'grounded',
            issues: [],
          },
          quality: {
            state: 'partial',
            segments: 2,
            described: 2,
            images: 0,
            tables: 2,
            cells: 4,
            issues: ['일부 주석은 확인이 필요합니다.'],
            notes: [],
          },
        })
      : null,
  );
  await userEvent.click((await screen.findAllByRole('button', { name: /memo\.md/ }))[0]);
  expect(await screen.findByText('테이블·컬렉션 2개 · 필드 4개')).toBeInTheDocument();
  expect(screen.getByText('읽은 내용 중 확인이 필요한 부분이 있습니다')).toBeInTheDocument();
  await userEvent.click(screen.getByText('확인이 필요한 항목 1개'));
  expect(screen.getByText('일부 주석은 확인이 필요합니다.')).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '운영 담당은 라이브운영팀이다.' }));
  expect(await screen.findByText('라이브운영팀이', { selector: 'mark' })).toBeInTheDocument();
});

test('a note of the reading is a quiet line: the document reads as complete, nothing to check', async () => {
  renderDocuments((url) =>
    url.endsWith('/documents/d-new/analysis')
      ? Response.json({
          ...analysis,
          quality: {
            state: 'complete',
            segments: 2,
            described: 2,
            images: 0,
            tables: 0,
            cells: 0,
            issues: [],
            notes: ['이미지 2개는 함께 올라오지 않아 alt 텍스트만 반영했습니다.'],
          },
        })
      : null,
  );
  await userEvent.click((await screen.findAllByRole('button', { name: /memo\.md/ }))[0]);
  const note = await screen.findByText(
    '이미지 2개는 함께 올라오지 않아 alt 텍스트만 반영했습니다.',
  );
  expect(note.tagName).toBe('P');
  expect(note.closest('section')).toHaveAttribute('data-state', 'complete');
  expect(screen.queryByText(/확인이 필요한 항목/)).not.toBeInTheDocument();
});

test('switching documents keeps the open panel and loads only its contents', async () => {
  const user = userEvent.setup();
  const next = {
    ...record('d-next', 'failed', '2026-09-24T10:00:00Z'),
    name: 'guide.md',
  };
  let finish!: (response: Response) => void;
  const loading = new Promise<Response>((resolve) => {
    finish = resolve;
  });
  renderDocuments((url) => {
    if (url.split('?')[0].endsWith('/documents')) {
      return Response.json({
        documents: [record('d-new', 'analyzed', '2026-09-24T09:00:00Z'), next],
      });
    }
    if (url.endsWith('/documents/d-next')) return loading;
    return null;
  });
  await user.click((await screen.findAllByRole('button', { name: /memo\.md/ }))[0]);
  const panel = screen.getByRole('region', { name: '문서' });
  await within(panel).findByRole('heading', { name: 'memo.md' });
  await user.click(screen.getByRole('button', { name: /guide\.md/ }));
  expect(screen.getByRole('region', { name: '문서' })).toBe(panel);
  expect(within(panel).getByRole('status')).toBeInTheDocument();
  expect(within(panel).queryByRole('heading', { name: 'memo.md' })).not.toBeInTheDocument();
  expect(within(panel).getByRole('button', { name: '문서 닫기' })).toBeEnabled();
  finish(Response.json(next));
  expect(await within(panel).findByRole('heading', { name: 'guide.md' })).toBeInTheDocument();
  expect(screen.getByRole('region', { name: '문서' })).toBe(panel);
});

test('a document reads beside its analysis: a claim lights its words, a proposal waits for review', async () => {
  const user = userEvent.setup();
  renderDocuments();
  await user.click((await screen.findAllByRole('button', { name: /memo\.md/ }))[0]);
  const analysisPanel = await screen.findByRole('complementary', { name: '분석 결과' });
  const discuss = screen.getByRole('button', { name: 'Knoria AI와 검토하기' });
  expect(discuss.closest('.document-head')).not.toBeNull();

  await user.click(within(analysisPanel).getByRole('tab', { name: /개체/ }));
  // The data confirmed a name the model read as a known one: said so, apart from a data match.
  expect(within(analysisPanel).getByText('모델이 읽고 데이터로 확인')).toBeInTheDocument();
  expect(within(analysisPanel).getByText('문서에만 있음')).toBeInTheDocument();
  await user.click(within(analysisPanel).getByRole('button', { name: /아스트라리 나이트메어/ }));
  expect(within(analysisPanel).getByText('entity/game/PC_ASTRARI')).toBeInTheDocument();
  const lit = document.querySelector('mark[data-active="true"]');
  expect(lit).toHaveTextContent('아스트라리 나이트메어');

  // One page at a time: the second is a step away, and a claim brings the first back.
  await user.click(screen.getByRole('button', { name: '다음 쪽' }));
  expect(await screen.findByText('부록에는 참고 자료만 있다.')).toBeInTheDocument();
  expect(screen.getByRole('combobox', { name: '쪽 고르기' })).toHaveValue('1');

  await user.click(within(analysisPanel).getByRole('tab', { name: /관계/ }));
  await user.click(within(analysisPanel).getByRole('button', { name: /운영한다/ }));
  expect(document.querySelector('mark[data-active="true"]')).toHaveTextContent('운영은');

  await user.click(within(analysisPanel).getByRole('tab', { name: /제안/ }));
  expect(
    within(analysisPanel).queryByRole('button', { name: 'Knoria AI와 검토하기' }),
  ).not.toBeInTheDocument();
  expect(
    await within(analysisPanel).findByText('이 문서에서 온 검토 대기 제안 1'),
  ).toBeInTheDocument();
  expect(within(analysisPanel).getByText('개념 추가: 팀')).toBeInTheDocument();
});

test('an open document is described as its row is, and its reading without names of the inside', async () => {
  renderDocuments();
  const row = (await screen.findAllByRole('button', { name: /memo\.md/ }))[0];
  const facts = row.querySelector('small')!.textContent!;
  await userEvent.click(row);
  const heading = await screen.findByRole('heading', { name: 'memo.md' });
  const head = heading.closest('header')!;
  expect(within(head).getByText(facts)).toBeInTheDocument();
  expect(head).not.toHaveTextContent(/조각|claude/);
  const panel = await screen.findByRole('complementary', { name: '분석 결과' });
  expect(within(panel).getByText('v1 · 지식 v14의 개념·관계로 읽음')).toBeInTheDocument();
  expect(panel).not.toHaveTextContent(/documents-extract-2|claude/);
});

test('a document read before the project knew anything says so', async () => {
  renderDocuments((url) =>
    url.endsWith('/documents/d-new/analysis')
      ? Response.json({ ...analysis, knowledge_version: null })
      : null,
  );
  await userEvent.click((await screen.findAllByRole('button', { name: /memo\.md/ }))[0]);
  expect(await screen.findByText('v1 · 지식이 생기기 전에 읽음')).toBeInTheDocument();
});

test('page reading is separate from the original and the reader can expand and restore it', async () => {
  const user = userEvent.setup();
  renderDocuments((url) => {
    if (!url.includes('/documents/d-new/segments')) return null;
    const start = Number(new URL(url, 'http://x').searchParams.get('start'));
    return Response.json({
      segments: [
        {
          ...pages[start],
          analysis: { summary: '현재 원문에 대한 분석입니다.', figures: [], model: 'm' },
        },
      ],
      total: pages.length,
    });
  });
  await user.click((await screen.findAllByRole('button', { name: /memo\.md/ }))[0]);
  const results = await screen.findByRole('complementary', { name: '분석 결과' });
  await user.click(within(results).getByRole('tab', { name: '분석' }));
  expect(await within(results).findByText('현재 원문에 대한 분석입니다.')).toBeInTheDocument();
  expect(document.querySelector('.document-viewer')).not.toHaveTextContent(
    '현재 원문에 대한 분석입니다.',
  );
  await user.click(screen.getByRole('button', { name: '원문 크게 보기' }));
  expect(results).toHaveAttribute('hidden');
  expect(screen.getByRole('button', { name: '분석 함께 보기' })).toHaveAttribute(
    'aria-pressed',
    'true',
  );
  await user.click(screen.getByRole('button', { name: '분석 함께 보기' }));
  expect(results).not.toHaveAttribute('hidden');
  expect(within(results).getByText('현재 원문에 대한 분석입니다.')).toBeInTheDocument();
});

test('on a page image every mention is a box in place, the chosen one lit', async () => {
  const page: Segment = {
    ...segment,
    kind: 'page',
    page: 1,
    image_key: 'pages/00000.png',
    blocks: [{ text, box: { left: 0.1, top: 0.2, width: 0.8, height: 0.05 } }],
    analysis: {
      kind: 'content',
      document_type: '보고서',
      purpose: '3분기 매출 공유',
      key_information: ['8월이 가장 높다'],
      uncertainties: ['연도가 없어 어느 해인지 불확실'],
      summary: '3분기 매출 막대그래프',
      figures: [
        {
          kind: 'chart',
          title: '월별 매출',
          description: '막대 3개',
          facts: ['9월 매출이 가장 높다'],
        },
      ],
      model: 'm',
    },
  };
  const box = { left: 0.1, top: 0.2, width: 0.3, height: 0.05 };
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => Response.json({ url: 'https://example.com/page.png' })),
  );
  const picked: string[] = [];
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DocumentViewer
        projectId="p1"
        documentId="d1"
        mediaType="application/pdf"
        outline={[
          {
            index: 0,
            kind: 'page',
            page: 1,
            start_s: null,
            end_s: null,
            title: '',
            has_image: true,
            summary: '',
            evidence: 2,
          },
        ]}
        at={0}
        segment={page}
        onGo={() => {}}
        marks={[
          {
            evidence: { ...evidence('아스트라리 나이트메어'), box },
            id: 'entity:e1',
            active: true,
          },
          {
            evidence: { ...evidence('라이브운영팀'), box: { ...box, left: 0.5 } },
            id: 'entity:e2',
            active: false,
          },
        ]}
        onPick={(id) => picked.push(id)}
      />
    </QueryClientProvider>,
  );
  // The box on the page (the words read from it are marked too, in its read text).
  const onPage = (name: string) =>
    screen.queryAllByRole('button', { name }).find((b) => b.classList.contains('segment-box'))!;
  await waitUntil(() => expect(onPage('아스트라리 나이트메어')).toBeTruthy());
  const lit = onPage('아스트라리 나이트메어');
  expect(lit).toHaveAttribute('data-active', 'true');
  expect(lit).toHaveStyle({ left: '10%', width: '30%' });
  await userEvent.click(onPage('라이브운영팀'));
  expect(picked).toEqual(['entity:e2']);
  // The original fills its viewer; AI reading is shown separately in the analysis panel.
  expect(screen.queryByRole('complementary', { name: 'AI 분석' })).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: '확대' }));
  expect(screen.getByText('125%')).toBeInTheDocument();
  expect(document.querySelector('.viewer-scaled-page')).toHaveStyle({ width: '125%' });
  expect(lit).toHaveStyle({ left: '10%', width: '30%' });
  await userEvent.click(screen.getByRole('button', { name: '너비 맞춤' }));
  expect(screen.getByText('100%')).toBeInTheDocument();
  // The lines read on the page are drawn on request.
  expect(document.querySelector('.segment-line')).toBeNull();
  await userEvent.click(screen.getByLabelText('판독한 줄 보기'));
  expect(document.querySelector('.segment-line')).not.toBeNull();
});

test("an Office file's own words are lit on the page its rendering drew them", async () => {
  const user = userEvent.setup();
  const drawn = { left: 0.1, top: 0.4, width: 0.6, height: 0.05 };
  // The rendered slide first (an image, its text layer), then the slide's own text.
  const slides: Segment[] = [
    { ...segment, kind: 'page', page: 1, title: '', image_key: 'pages/00000.png' },
    { ...segment, index: 1, kind: 'slide', page: 1, title: '운영 계획' },
  ];
  const own = { ...evidence('운영은 라이브운영팀이 맡는다'), segment: 1 };
  const office: DocumentAnalysis = {
    ...analysis,
    entities: analysis.entities.map((e) => ({
      ...e,
      mentions: e.mentions.map((m) => ({ ...m, segment: 1 })),
    })),
    relations: [
      { ...analysis.relations[0], evidence: { ...own, page: { segment: 0, box: drawn } } },
    ],
    class_proposals: [],
  };
  renderDocuments((url) => {
    if (url.includes('/documents/d-new/segments')) {
      const start = Number(new URL(url, 'http://x').searchParams.get('start'));
      return Response.json({ segments: [slides[start]], total: slides.length });
    }
    if (url.endsWith('/documents/d-new/outline'))
      return Response.json({
        document_id: 'd-new',
        analysis_version: 1,
        items: slides.map((p) => ({
          ...p,
          has_image: !!p.image_key,
          summary: '',
          evidence: p.index === 0 ? 1 : 3,
        })),
      });
    if (url.endsWith('/documents/d-new/analysis')) return Response.json(office);
    if (url.includes('/documents/d-new/pages/0'))
      return Response.json({ url: 'https://example.com/slide-1.png' });
    return null;
  });
  await user.click((await screen.findAllByRole('button', { name: /memo\.md/ }))[0]);
  const analysisPanel = await screen.findByRole('complementary', { name: '분석 결과' });
  await user.click(within(analysisPanel).getByRole('tab', { name: /관계/ }));
  await user.click(within(analysisPanel).getByRole('button', { name: /운영한다/ }));
  // Taken to the slide's page, its words lit where the page shows them.
  const lit = await screen.findByRole('button', { name: '운영은 라이브운영팀이 맡는다' });
  expect(lit).toHaveAttribute('data-active', 'true');
  expect(lit).toHaveStyle({ left: '10%', top: '40%', width: '60%' });
  // The page's own read text is not marked by the file's words: they are not its words.
  expect(document.querySelector('.segment-read mark[data-active="true"]')).toBeNull();
  // In the slide's own text (its own tab), the same claim lights its words.
  await user.click(screen.getByRole('tab', { name: /원문 텍스트/ }));
  await waitUntil(() =>
    expect(document.querySelector('mark[data-active="true"]')).toHaveTextContent('운영은'),
  );
});

test('documents are added from a dialog, and a long list pages and filters by name', async () => {
  const user = userEvent.setup();
  const many = Array.from({ length: 25 }, (_, i) => ({
    ...record(`d${i}`, 'analyzed', `2026-09-${String(24 - (i % 20)).padStart(2, '0')}T00:00:00Z`),
    name: `report-${String(i).padStart(2, '0')}.pdf`,
  }));
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) => {
      const side = sideKnowledge(url);
      if (side) return side;
      if (url.split('?')[0].endsWith('/documents')) return Response.json({ documents: many });
      if (url.endsWith('/knowledge/changes?status=pending')) return Response.json({ changes: [] });
      return Response.json({});
    }),
  );
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DocumentsView projectId="p1" canEdit />
    </QueryClientProvider>,
  );
  expect(await screen.findByText('1–20 / 25')).toBeInTheDocument();
  expect(screen.getAllByRole('button', { name: /report-/ })).toHaveLength(20);
  await user.click(screen.getByRole('button', { name: '다음 쪽' }));
  expect(screen.getByText('21–25 / 25')).toBeInTheDocument();
  expect(screen.getAllByRole('button', { name: /report-/ })).toHaveLength(5);

  await user.type(screen.getByRole('searchbox', { name: '파일·폴더·웹사이트 찾기' }), 'report-0');
  expect(screen.getAllByRole('button', { name: /report-0/ })).toHaveLength(10);
  expect(screen.queryByRole('navigation', { name: '문서 쪽' })).toBeNull();

  // No drop zone in the list: adding opens its own dialog.
  expect(screen.queryByText('문서를 끌어 놓거나 골라서 올리세요')).toBeNull();
  await user.click(screen.getByRole('button', { name: '문서 추가' }));
  await user.click(screen.getByRole('button', { name: /파일\s*PDF/ }));
  const dialog = screen.getByRole('dialog', { name: '문서 추가' });
  expect(within(dialog).getByText('문서를 끌어 놓거나 골라서 올리세요')).toBeInTheDocument();
  expect(within(dialog).getByLabelText('올릴 문서')).toBeInTheDocument();
});

test('a document analysed again shows as running at once, and reads stay so until it settles', async () => {
  const user = userEvent.setup();
  // The store's reads trail the write that starts it: the answer to the start, and reads
  // after it, still say "analyzed" as before, until the new analysis is there.
  let settled = false;
  const posted: string[] = [];
  const bodies: unknown[] = [];
  renderDocuments((url, init) => {
    if (url.endsWith('/documents/d-new/reanalyze') && init?.method === 'POST') {
      posted.push(url);
      bodies.push(JSON.parse(String(init.body)));
      return Response.json(record('d-new', 'analyzed', '2026-09-24T09:00:00Z'));
    }
    if (url.endsWith('/documents/d-new') && posted.length) {
      return Response.json(
        settled
          ? {
              ...record('d-new', 'analyzed', '2026-09-24T09:00:00Z'),
              analysis_version: 2,
              instructions: '표의 각주까지',
            }
          : record('d-new', 'analyzed', '2026-09-24T09:00:00Z'),
      );
    }
    return null;
  });
  await user.click((await screen.findAllByRole('button', { name: /memo\.md/ }))[0]);
  // It asks first what to look for this time; the words go with the request.
  await user.click(await screen.findByRole('button', { name: '다시 분석' }));
  expect(posted).toHaveLength(0);
  await user.type(
    screen.getByRole('textbox', { name: '이번 분석에서 더 살펴볼 것 (선택)' }),
    '표의 각주까지',
  );
  await user.click(screen.getByRole('button', { name: '다시 분석 시작' }));
  expect(posted).toHaveLength(1);
  expect(bodies).toEqual([{ instructions: '표의 각주까지' }]);
  // Running from the start, in the document and on its card, whatever the reads say.
  const head = await screen.findByRole('heading', { name: 'memo.md' });
  const status = () => head.parentElement!.querySelector('.document-status')!.textContent;
  await waitUntil(() => expect(status()).toContain('원문 나누기'));
  expect(screen.getByRole('button', { name: '다시 분석' })).toBeDisabled();
  // Where its results were, how far it has come; the analysis before put away until asked.
  const working = screen.getByRole('region', { name: '다시 분석하는 중' });
  expect(within(working).getByRole('status')).toHaveTextContent('원문 나누기');
  expect(screen.queryByRole('complementary', { name: '분석 결과' })).toBeNull();
  await user.click(within(working).getByRole('button', { name: '이전 분석 보기' }));
  expect(await screen.findByRole('complementary', { name: '분석 결과' })).toBeInTheDocument();
  expect(screen.getAllByRole('button', { name: /memo\.md/ })[0]).toHaveTextContent('원문 나누기');
  // The new analysis comes: it settles, read again without a reload.
  settled = true;
  await waitUntil(() => expect(status()).toContain('분석 완료'));
  // Asked again, the form starts from what this analysis was asked to look for.
  await user.click(screen.getByRole('button', { name: '다시 분석' }));
  expect(screen.getByRole('textbox', { name: '이번 분석에서 더 살펴볼 것 (선택)' })).toHaveValue(
    '표의 각주까지',
  );
}, 20_000);

test('connection materials show their source and can be filtered without hiding same-name documents', async () => {
  renderDocuments((url) =>
    url.split('?')[0].endsWith('/documents')
      ? Response.json({
          documents: [
            {
              ...record('d-new', 'analyzed', '2026-10-01T00:00:00Z'),
              connection_material: true,
              connections: [{ source_id: 's1', source_name: '운영 DB' }],
            },
            record('d-old', 'failed', '2026-09-01T00:00:00Z'),
          ],
        })
      : null,
  );
  expect(await screen.findByText('연결 설명 자료 · 운영 DB')).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '연결 자료' }));
  expect(screen.getAllByRole('button', { name: /memo\.md/ })).toHaveLength(1);
  await userEvent.click(screen.getByRole('button', { name: /memo\.md/ }));
  expect(await screen.findByRole('button', { name: '삭제' })).toBeDisabled();
  await userEvent.click(screen.getByRole('button', { name: '일반 문서' }));
  expect(screen.getAllByRole('button', { name: /memo\.md/ })).toHaveLength(1);
  expect(screen.getByRole('button', { name: /memo\.md/ })).toHaveTextContent('분석 실패');
});

test('an older API without use metadata does not mislabel a document as general', async () => {
  renderDocuments((url) =>
    url.split('?')[0].endsWith('/documents')
      ? Response.json({
          documents: [
            {
              ...record('d-new', 'analyzed', '2026-10-01T00:00:00Z'),
              connection_material: undefined,
            },
          ],
        })
      : null,
  );
  const row = await screen.findByRole('button', { name: /memo\.md/ });
  expect(row).not.toHaveTextContent('일반 문서');
  await userEvent.click(screen.getByRole('button', { name: '일반 문서' }));
  expect(screen.queryByRole('button', { name: /memo\.md/ })).not.toBeInTheDocument();
});

test('a website reads as one more row, and its window holds its knowledge one tab away', async () => {
  const analyzed = {
    id: 'i',
    collection_id: 'c',
    version: 3,
    phase: 'review',
    total: 2,
    completed: 2,
    failed: 0,
    unchanged: 0,
    error: '',
    warnings: [],
    change_ids: [],
  } as CollectionImport;
  const collection = {
    id: 'c',
    name: 'docs.example.com',
    active_import: 'i',
    pending_import: '',
    documents: 2,
    import: analyzed,
  } as DocumentCollection;
  const site = {
    id: 'w',
    start_url: 'https://docs.example.com/admin/',
    phase: 'imported',
    collection_id: 'c',
    import_id: 'i',
  } as WebSource;
  vi.spyOn(webApi, 'list').mockResolvedValue({ sources: [site] });
  vi.spyOn(collectionApi, 'list').mockResolvedValue({ collections: [collection] });
  vi.spyOn(collectionApi, 'read').mockResolvedValue({
    collection,
    import: analyzed,
    items: [],
    total: 0,
    counts: { new: 2, changed: 0, unchanged: 0 },
  });
  try {
    const user = userEvent.setup();
    renderDocuments();
    const row = await screen.findByRole('button', { name: /docs\.example\.com/ });
    // As the file rows: its state in their colours, no button of its own beside it.
    expect(row.querySelector('.document-status')).toHaveAttribute('data-status', 'analyzed');
    expect(row).toHaveTextContent('분석 완료 · 사용 가능');
    expect(row).toHaveTextContent('https://docs.example.com/admin/');
    expect(screen.queryByRole('button', { name: '분석 지식 보기' })).not.toBeInTheDocument();
    await user.click(row);
    const window = await screen.findByRole('dialog', { name: 'docs.example.com' });
    expect(await within(window).findByRole('tab', { name: '자료' })).toHaveAttribute(
      'aria-selected',
      'true',
    );
    const knowledge = within(window).getByRole('tab', { name: '지식 그래프' });
    const back = within(window).getByRole('button', { name: '문서 목록' });
    await user.click(within(window).getByRole('button', { name: '분석 지식 보기' }));
    expect(knowledge).toHaveAttribute('aria-selected', 'true');
    await user.click(back);
    expect(screen.queryByRole('dialog', { name: 'docs.example.com' })).not.toBeInTheDocument();
  } finally {
    vi.restoreAllMocks();
  }
});

test("an Office file's rendered pages and its own text are two views, a tab each", async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => Response.json({ url: 'https://example.com/page.png' })),
  );
  const item = (index: number, kind: Segment['kind'], has_image: boolean, title = '') => ({
    index,
    kind,
    page: kind === 'page' ? index + 1 : null,
    start_s: null,
    end_s: null,
    title,
    has_image,
    summary: '',
    evidence: index === 2 ? 2 : 0,
  });
  const outline = [
    item(0, 'page', true),
    item(1, 'page', true),
    item(2, 'section', false, '1. 목적'),
    item(3, 'section', false, '2. 지점'),
  ];
  const went: number[] = [];
  const view = (at: number) => (
    <QueryClientProvider client={new QueryClient()}>
      <DocumentViewer
        projectId="p1"
        documentId="d1"
        mediaType="application/vnd.openxmlformats-officedocument.presentationml.presentation"
        outline={outline}
        at={at}
        segment={
          at < 2
            ? { ...segment, index: at, kind: 'page', page: at + 1, image_key: 'pages/00000.png' }
            : { ...segment, index: at, title: '1. 목적' }
        }
        onGo={(index) => went.push(index)}
        marks={[]}
        onPick={() => {}}
      />
    </QueryClientProvider>
  );
  const { rerender } = render(view(0));
  const tabs = screen.getByRole('tablist', { name: '원문 보기' });
  // A presentation's rendered pages are its slides; its own text is a tab apart.
  expect(within(tabs).getByRole('tab', { name: '슬라이드' })).toHaveAttribute(
    'aria-selected',
    'true',
  );
  const rail = screen.getByRole('navigation', { name: '쪽별 근거' });
  expect(
    within(rail)
      .getAllByRole('button')
      .map((b) => b.getAttribute('aria-label')),
  ).toEqual(['슬라이드 1', '슬라이드 2']);
  expect(screen.getByText('1 / 2')).toBeInTheDocument();
  await userEvent.click(within(tabs).getByRole('tab', { name: /원문 텍스트/ }));
  expect(went).toEqual([2]);
  // On a piece of the own text (a claim there takes the viewer to it), that tab is shown.
  rerender(view(2));
  expect(within(tabs).getByRole('tab', { name: /원문 텍스트/ })).toHaveAttribute(
    'aria-selected',
    'true',
  );
  const own = within(screen.getByRole('navigation', { name: '쪽별 근거' })).getAllByRole('button');
  expect(own).toHaveLength(2);
  expect(own[0]).toHaveTextContent('1. 목적');
  expect(own[0]).not.toHaveTextContent('조각 3');
  // Back to the slides, where it was.
  await userEvent.click(within(tabs).getByRole('tab', { name: '슬라이드' }));
  expect(went).toEqual([2, 0]);
});

test("a page image that fails is fetched again once, and one page's failure is not the next's", async () => {
  const { fireEvent } = await import('@testing-library/react');
  let served = 0;
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => Response.json({ url: `https://example.com/page-${++served}.png` })),
  );
  const page = (index: number): Segment => ({
    ...segment,
    index,
    kind: 'page',
    page: index + 1,
    image_key: `pages/0000${index}.png`,
  });
  const outline = [0, 1].map((index) => ({
    index,
    kind: 'page' as const,
    page: index + 1,
    start_s: null,
    end_s: null,
    title: '',
    has_image: true,
    summary: '',
    evidence: 0,
  }));
  const client = new QueryClient();
  const view = (at: number) => (
    <QueryClientProvider client={client}>
      <DocumentViewer
        projectId="p1"
        documentId="d1"
        mediaType="application/pdf"
        outline={outline}
        at={at}
        segment={page(at)}
        onGo={() => {}}
        marks={[]}
        onPick={() => {}}
      />
    </QueryClientProvider>
  );
  const { rerender } = render(view(0));
  const image = () => document.querySelector('.segment-image img') as HTMLImageElement;
  await waitUntil(() => expect(image()).not.toBeNull());
  const first = image().src;
  fireEvent.error(image());
  // A lapsed link is fetched again: a new one, shown.
  await waitUntil(() => expect(image()?.src).not.toBe(first));
  fireEvent.error(image());
  expect(await screen.findByText('이 쪽의 원본 이미지를 불러오지 못했습니다.')).toBeInTheDocument();
  rerender(view(1));
  await waitUntil(() => expect(image()).not.toBeNull());
});
