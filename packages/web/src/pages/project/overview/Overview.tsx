import { ArrowUp, History, MessagesSquare } from 'lucide-react';
import { useMemo, useRef, useState, type ReactNode } from 'react';
import { Popover, anchorOf, type Anchor } from '../../../components/glass/Popover';
import type { DocumentRecord } from '../../../lib/documents';
import type { ChangeSet, KnowledgeSnapshot, KnowledgeVersion } from '../../../lib/knowledge';
import {
  attention,
  attentionCount,
  conceptRows,
  documentsCard,
  growth,
  share,
  sourceCards,
  type Share,
} from '../../../lib/overview';
import type { Conversation } from '../../../lib/questions';
import type { Source } from '../../../lib/sources';
import { ApiCardView, ConceptRowView, DocumentsCardView, SourceCardView } from './Cards';
import { Links, type Link } from './Links';
import { GraphGlow, GrowthChart } from './Panels';
import './overview.css';

/** Where the overview leads: one thing on its own, over the canvas. */
export type Open =
  | { view: 'source'; id: string }
  | { view: 'documents'; id?: string }
  | { view: 'knowledge'; concept?: string; list?: 'proposals' | 'reviews' }
  | { view: 'conversation'; id?: string; ask?: string };

type Pop =
  | { kind: 'source'; id: string }
  | { kind: 'documents' }
  | { kind: 'api' }
  | { kind: 'concept'; id: string }
  | { kind: 'attention' };

const MAX_CONCEPTS = 8;
const DOCUMENTS = 'documents';

function Row({ label, value, warm = false }: { label: string; value: Share; warm?: boolean }) {
  const pct = Math.round(share(value) * 100);
  return (
    <li className="popover-row">
      <div>
        <span>{label}</span>
        <strong>
          {value.part}
          <span className="of"> / {value.whole}</span>
        </strong>
      </div>
      <span className={`meter${warm ? ' warm' : ''}`} aria-hidden="true">
        <span style={{ width: `${pct}%` }} />
      </span>
    </li>
  );
}

function Figures({ items }: { items: [string, ReactNode][] }) {
  return (
    <dl className="popover-figures">
      {items.map(([label, value]) => (
        <div key={label}>
          <dt>{label}</dt>
          <dd className="figure">{value}</dd>
        </div>
      ))}
    </dl>
  );
}

/**
 * The project at a glance (docs/DESIGN.md): its sources as cards, feeding the concepts
 * they hold; the knowledge graph as the light behind; what waits for a person; how the
 * knowledge grew; and a question bar. A card opens a popover; ↗ opens it on its own.
 */
export function Overview({
  name,
  snapshot,
  version,
  sources,
  running,
  documents,
  changes,
  versions,
  conversations,
  canAsk,
  canEdit,
  onOpen,
  onConnect,
  onUploadCsv,
}: {
  name: string;
  snapshot: KnowledgeSnapshot | undefined;
  version: number | undefined;
  sources: Source[];
  /** What each running analysis is doing, by source id. */
  running: Map<string, string>;
  documents: DocumentRecord[];
  changes: ChangeSet[];
  versions: KnowledgeVersion[];
  conversations: Conversation[];
  canAsk: boolean;
  canEdit: boolean;
  onOpen: (open: Open) => void;
  onConnect: () => void;
  onUploadCsv: () => void;
}) {
  const [pop, setPop] = useState<{ pop: Pop; anchor: Anchor } | null>(null);
  const [text, setText] = useState('');
  const canvas = useRef<HTMLDivElement>(null);
  // Where each card is, for the curves between them; the same maps for the page's life.
  const [sourceEls] = useState(() => new Map<string, HTMLElement>());
  const [conceptEls] = useState(() => new Map<string, HTMLElement>());

  const cards = useMemo(() => sourceCards(sources, snapshot), [sources, snapshot]);
  const concepts = useMemo(() => conceptRows(snapshot, documents), [snapshot, documents]);
  const shown = concepts.slice(0, MAX_CONCEPTS);
  const docs = useMemo(() => documentsCard(documents), [documents]);
  const waiting = useMemo(
    () => attention(snapshot, changes, documents),
    [snapshot, changes, documents],
  );
  const points = useMemo(() => growth(versions), [versions]);
  const most = Math.max(1, ...shown.map((c) => c.tables + c.documents.length));
  const selectedConcept = pop?.pop.kind === 'concept' ? pop.pop.id : null;
  const selectedSource =
    pop?.pop.kind === 'source' ? pop.pop.id : pop?.pop.kind === 'documents' ? DOCUMENTS : null;
  const links: Link[] = useMemo(
    () =>
      shown.flatMap((c) => [
        ...c.sources.map((s) => ({
          from: s,
          to: c.name,
          lit: selectedConcept === c.name || selectedSource === s,
        })),
        ...(c.documents.length
          ? [
              {
                from: DOCUMENTS,
                to: c.name,
                lit: selectedConcept === c.name || selectedSource === DOCUMENTS,
              },
            ]
          : []),
      ]),
    [shown, selectedConcept, selectedSource],
  );

  const open = (next: Pop, element: Element) =>
    setPop((current) =>
      current && JSON.stringify(current.pop) === JSON.stringify(next)
        ? null
        : { pop: next, anchor: anchorOf(element) },
    );
  const expand = (target: Open) => {
    setPop(null);
    onOpen(target);
  };
  const register =
    (map: Map<string, HTMLElement>, key: string) => (element: HTMLElement | null) => {
      if (element) map.set(key, element);
      else map.delete(key);
    };
  const labelOf = (concept: string) =>
    snapshot?.concepts?.find((c) => c.name === concept)?.label ?? concept;

  const send = () => {
    const question = text.trim();
    if (!question || !canAsk) return;
    setText('');
    onOpen({ view: 'conversation', ask: question });
  };

  return (
    <div className="overview" ref={canvas}>
      <Links container={canvas} from={sourceEls} to={conceptEls} links={links} />

      <section className="overview-sources" aria-label="소스">
        <p className="section-label">
          소스 <em>sources</em>
        </p>
        <div className="card-stack">
          {cards.map((source) => (
            <SourceCardView
              key={source.id}
              ref={register(sourceEls, source.id)}
              source={source}
              progress={running.get(source.id)}
              expanded={selectedSource === source.id}
              onPress={(element) => open({ kind: 'source', id: source.id }, element)}
            />
          ))}
          {!cards.length && (
            <div className="glass-card empty-source">
              <p>
                데이터베이스를 연결하면 분석이 테이블과 조인, 지표를 스스로 찾아 지식으로 만듭니다.
              </p>
              {canEdit ? (
                <div className="empty-actions">
                  <button type="button" className="button button-primary" onClick={onConnect}>
                    연결하기
                  </button>
                  <button type="button" className="button button-ghost" onClick={onUploadCsv}>
                    CSV 올리기
                  </button>
                </div>
              ) : (
                <p className="popover-note">연결은 편집 권한이 있는 사람이 할 수 있습니다.</p>
              )}
            </div>
          )}
          <DocumentsCardView
            ref={register(sourceEls, DOCUMENTS)}
            documents={docs}
            expanded={selectedSource === DOCUMENTS}
            onPress={(element) => open({ kind: 'documents' }, element)}
          />
          <ApiCardView
            expanded={pop?.pop.kind === 'api'}
            onPress={(element) => open({ kind: 'api' }, element)}
          />
        </div>
      </section>

      <section className="overview-concepts" aria-label="개념">
        <p className="section-label">
          개념 <em>concepts · {concepts.length}</em>
        </p>
        <div className="card-stack tight">
          {shown.map((concept) => (
            <ConceptRowView
              key={concept.name}
              ref={register(conceptEls, concept.name)}
              concept={concept}
              most={most}
              expanded={selectedConcept === concept.name}
              onPress={(element) => open({ kind: 'concept', id: concept.name }, element)}
            />
          ))}
          {concepts.length > shown.length && (
            <button
              type="button"
              className="more-link"
              onClick={() => onOpen({ view: 'knowledge' })}
            >
              +{concepts.length - shown.length}개 더 · 지식 그래프에서 보기
            </button>
          )}
        </div>
      </section>

      <section className="glass overview-graph" aria-label="지식 그래프">
        <header className="panel-head">
          <p className="section-label">
            지식 그래프 <em>knowledge · v{version ?? '—'}</em>
          </p>
          <button
            type="button"
            className="panel-link"
            onClick={() => onOpen({ view: 'knowledge' })}
          >
            펼쳐 보기
          </button>
        </header>
        {snapshot ? (
          <GraphGlow
            snapshot={snapshot}
            selected={selectedConcept}
            onPick={(concept, element) => open({ kind: 'concept', id: concept }, element)}
          />
        ) : (
          <p className="panel-empty">분석이 끝나면 지식 그래프가 여기에 떠오릅니다.</p>
        )}
      </section>

      <section className="glass overview-growth" aria-label="지식의 흐름">
        <header className="panel-head">
          <p className="section-label">
            지식의 흐름 <em>versions · {points.length}</em>
          </p>
          <span className="growth-legend">
            <i className="metrics" /> 검증된 지표 <i className="joins" /> 조인{' '}
            <i className="tables" /> 테이블
          </span>
        </header>
        {points.length ? <GrowthChart points={points} /> : <p className="panel-empty">—</p>}
      </section>

      <aside className="overview-rail" aria-label="확인할 것과 최근 대화">
        {attentionCount(waiting) > 0 && (
          <button
            type="button"
            className="glass-card attention attention-card"
            aria-expanded={pop?.pop.kind === 'attention'}
            onClick={(event) => open({ kind: 'attention' }, event.currentTarget)}
          >
            <p className="section-label">
              확인할 것 <em>review</em>
            </p>
            <ul>
              {waiting.pending.length > 0 && (
                <li>
                  <span>검토 대기 변경</span>
                  <span className="pill-count warm">{waiting.pending.length}</span>
                </li>
              )}
              {waiting.proposals > 0 && (
                <li>
                  <span>재분석이 바꾼 지표</span>
                  <span className="pill-count warm">{waiting.proposals}</span>
                </li>
              )}
              {waiting.doubted.length > 0 && (
                <li>
                  <span>확인 필요한 개념</span>
                  <span className="pill-count warm">{waiting.doubted.length}</span>
                </li>
              )}
              {waiting.failedDocuments > 0 && (
                <li>
                  <span>분석 실패 문서</span>
                  <span className="pill-count warm">{waiting.failedDocuments}</span>
                </li>
              )}
            </ul>
          </button>
        )}
        {(snapshot?.terms?.length ?? 0) > 0 && (
          <div className="glass terms-strip" aria-label="배운 용어">
            <p className="section-label">
              배운 용어 <em>terms</em>
            </p>
            {snapshot!.terms!.slice(0, 6).map((t) => (
              <button
                key={t.term}
                type="button"
                title={t.meaning}
                onClick={() => onOpen({ view: 'knowledge' })}
              >
                #{t.term}
              </button>
            ))}
          </div>
        )}
        <section className="glass overview-recent" aria-label="최근 대화">
          <header className="panel-head">
            <p className="section-label">
              최근 대화 <em>conversations</em>
            </p>
            <History size={15} aria-hidden="true" />
          </header>
          <ul>
            {conversations.slice(0, 5).map((c) => (
              <li key={c.id}>
                <button type="button" onClick={() => onOpen({ view: 'conversation', id: c.id })}>
                  <MessagesSquare size={14} aria-hidden="true" />
                  <span>{c.title}</span>
                </button>
              </li>
            ))}
            {!conversations.length && <li className="panel-empty">아직 대화가 없습니다.</li>}
          </ul>
        </section>
      </aside>

      <form
        className="glass ask-bar"
        onSubmit={(event) => {
          event.preventDefault();
          send();
        }}
      >
        <label className="visually-hidden" htmlFor="overview-question">
          질문
        </label>
        <input
          id="overview-question"
          value={text}
          disabled={!canAsk}
          onChange={(event) => setText(event.target.value)}
          placeholder={
            canAsk
              ? `${name}의 지식에 물어보세요 · 예: 7월 국가별 매출 상위 5개`
              : '질문은 데이터베이스 분석이 끝난 뒤 할 수 있습니다.'
          }
        />
        <button type="submit" aria-label="질문 보내기" disabled={!canAsk || !text.trim()}>
          <ArrowUp size={17} aria-hidden="true" />
        </button>
      </form>

      {pop && (
        <Popover
          anchor={pop.anchor}
          onClose={() => setPop(null)}
          attention={pop.pop.kind === 'attention'}
          {...popoverContent(pop.pop)}
        />
      )}
    </div>
  );

  function popoverContent(p: Pop): {
    title: string;
    kicker: string;
    onExpand?: () => void;
    children: ReactNode;
  } {
    if (p.kind === 'source') {
      const source = cards.find((s) => s.id === p.id)!;
      const tables = (snapshot?.tables ?? []).filter((t) => t.source_id === p.id);
      return {
        kicker: '데이터베이스',
        title: source.name,
        onExpand: () => expand({ view: 'source', id: p.id }),
        children: (
          <>
            <Figures
              items={[
                ['테이블', source.tables],
                ['조인', source.joins],
                ['지표', source.metrics.part],
              ]}
            />
            <ul className="popover-rows">
              <Row label="SQL이 확인된 지표" value={source.metrics} />
              <Row label="행 키를 센 테이블" value={source.keys} />
              <Row label="개념에 이어진 테이블" value={source.concepts} />
            </ul>
            <ul className="popover-list">
              {tables.slice(0, 5).map((t) => (
                <li key={t.id}>
                  <button type="button" onClick={() => expand({ view: 'source', id: p.id })}>
                    <span>{t.label || t.name}</span>
                    <span>{t.rows?.toLocaleString('ko') ?? ''}</span>
                  </button>
                </li>
              ))}
            </ul>
          </>
        ),
      };
    }
    if (p.kind === 'documents') {
      return {
        kicker: '문서',
        title: `문서 ${docs.total}개`,
        onExpand: () => expand({ view: 'documents' }),
        children: (
          <>
            <Figures
              items={[
                ['분석 완료', docs.analyzed],
                ['쪽', docs.pages],
                ['개체', docs.instances],
              ]}
            />
            <ul className="popover-list">
              {documents.slice(0, 6).map((d) => (
                <li key={d.id}>
                  <button type="button" onClick={() => expand({ view: 'documents', id: d.id })}>
                    <span>{d.name}</span>
                    <span>{d.status === 'analyzed' ? `${d.segments}쪽` : d.status}</span>
                  </button>
                </li>
              ))}
            </ul>
          </>
        ),
      };
    }
    if (p.kind === 'api') {
      return {
        kicker: 'API',
        title: '연결한 API가 없습니다',
        children: (
          <p className="popover-note">
            API를 연결하면 응답의 개체가 데이터베이스·문서와 같은 개념에 붙습니다.
          </p>
        ),
      };
    }
    if (p.kind === 'concept') {
      const row = concepts.find((c) => c.name === p.id);
      const relations = (snapshot?.concept_relations ?? []).filter(
        (r) => r.subject === p.id || r.object === p.id,
      );
      const peers = [...new Set(relations.map((r) => (r.subject === p.id ? r.object : r.subject)))];
      return {
        kicker: '개념',
        title: labelOf(p.id),
        onExpand: () => expand({ view: 'knowledge', concept: p.id }),
        children: (
          <>
            <Figures
              items={[
                ['테이블', row?.tables ?? 0],
                ['지표', row?.metrics ?? 0],
                ['문서', row?.documents.length ?? 0],
              ]}
            />
            {peers.length > 0 ? (
              <ul className="popover-list">
                {peers.slice(0, 7).map((peer) => (
                  <li key={peer}>
                    <button
                      type="button"
                      onClick={() => {
                        const element = conceptEls.get(peer);
                        if (element) open({ kind: 'concept', id: peer }, element);
                        else expand({ view: 'knowledge', concept: peer });
                      }}
                    >
                      <span>{labelOf(peer)}</span>
                      <span>
                        {relations.filter((r) => r.subject === peer || r.object === peer).length}
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="popover-note">이어진 다른 개념이 없습니다.</p>
            )}
            {(row?.problems ?? 0) > 0 && (
              <p className="popover-note warm">확인이 필요한 점 {row?.problems}개</p>
            )}
          </>
        ),
      };
    }
    return {
      kicker: '확인할 것',
      title: `사람이 볼 것 ${attentionCount(waiting)}개`,
      onExpand: () => expand({ view: 'knowledge', list: 'proposals' }),
      children: (
        <>
          <ul className="popover-list">
            {waiting.pending.slice(0, 6).map((c) => (
              <li key={c.id}>
                <button
                  type="button"
                  onClick={() => expand({ view: 'knowledge', list: 'proposals' })}
                >
                  <span>{c.title}</span>
                  <span>{c.changes.length}</span>
                </button>
              </li>
            ))}
            {waiting.doubted.map((c) => (
              <li key={c.name}>
                <button
                  type="button"
                  onClick={() => expand({ view: 'knowledge', concept: c.name })}
                >
                  <span>개념 {c.label}</span>
                  <span>확인 {c.problems.length}</span>
                </button>
              </li>
            ))}
          </ul>
          {waiting.proposals > 0 && (
            <p className="popover-note">
              재분석이 다르게 정의한 지표 {waiting.proposals}개가 승인을 기다립니다.
            </p>
          )}
        </>
      ),
    };
  }
}
