import { ChevronLeft, ChevronRight, FileText, MessageSquareText } from 'lucide-react';
import { useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { DocumentReference } from './document-references';
import './answer-board.css';

export function AnswerDocumentBoard({
  documents,
  selected,
  onSelect,
}: {
  documents: DocumentReference[];
  selected?: string;
  onSelect: (id: string) => void;
}) {
  const { t } = useTranslation('project');
  const id = useId().replace(/:/g, '');
  const [page, setPage] = useState(0);
  const pages = Math.ceil(documents.length / 4);
  const current = Math.min(page, Math.max(0, pages - 1));
  const shown = documents.slice(current * 4, current * 4 + 4);
  return (
    <section className="answer-board answer-document-board" aria-label={t('explorer.citationMap')}>
      <div className="answer-board-toolbar">
        <div className="answer-board-subject">
          <strong>{t('explorer.citationMap')}</strong>
        </div>
      </div>
      <div className="answer-board-viewport">
        <svg
          viewBox="0 0 800 460"
          className="answer-board-scene"
          role="group"
          aria-label={t('explorer.citationMap')}
        >
          <defs>
            <linearGradient id={`${id}-paper`} x1="0" y1="0" x2="0" y2="1">
              <stop stopColor="var(--scene-cap-hi)" />
              <stop offset="1" stopColor="var(--scene-cap-lo)" />
            </linearGradient>
          </defs>
          <path d="M170 64H630L770 399L755 420H45L30 399Z" fill="var(--scene-shadow)" />
          <path
            d="M170 51H630L770 399H30Z"
            fill="var(--scene-floor-hi)"
            stroke="var(--scene-floor-edge)"
          />
          <g aria-hidden="true">
            <path
              d="M330 126L394 94L470 128L406 166Z"
              fill="var(--scene-block)"
              stroke="var(--scene-block-edge)"
            />
            <path d="M330 126L406 166V184L330 143Z" fill="var(--scene-block-side)" />
            <path d="M406 166L470 128V145L406 184Z" fill="var(--scene-block-deep)" />
            <MessageSquareText x="385" y="105" size={30} color="var(--scene-lit)" />
            <text x="400" y="83" className="board-source-label">
              {t('explorer.thisAnswer')}
            </text>
          </g>
          {shown.map((document, index) => {
            const x = 400 + (index - (shown.length - 1) / 2) * 172;
            return (
              <g
                key={document.id}
                className="answer-board-document"
                role="button"
                tabIndex={0}
                aria-label={`${document.name} · ${t('documentAnswer.count', { count: document.quotes.length })}`}
                aria-pressed={selected === document.id}
                onClick={() => onSelect(document.id)}
                onKeyDown={(event) => {
                  if (['Enter', ' '].includes(event.key)) {
                    event.preventDefault();
                    onSelect(document.id);
                  }
                }}
              >
                <title>{document.name}</title>
                <path
                  d={`M400 184C400 223 ${x} 213 ${x} 258`}
                  fill="none"
                  stroke={selected === document.id ? 'var(--scene-lit)' : 'var(--scene-line)'}
                  strokeWidth={selected === document.id ? 3 : 2}
                  strokeDasharray={selected === document.id ? undefined : '4 5'}
                />
                <g transform={`translate(${x},315)`}>
                  <ellipse cx="0" cy="39" rx="70" ry="18" fill="var(--scene-shadow)" />
                  {[14, 7, 0].map((offset) => (
                    <g key={offset} transform={`translate(0,${offset})`}>
                      <path
                        d="M-62 -13L-12 -40L62 -9L12 20Z"
                        fill="var(--scene-block)"
                        stroke="var(--scene-block-edge)"
                      />
                      <path d="M-62 -13L12 20V25L-62 -8Z" fill="var(--scene-block-side)" />
                    </g>
                  ))}
                  <path
                    d="M-45 -84H20L46 -57V4H-45Z"
                    fill={`url(#${id}-paper)`}
                    stroke={selected === document.id ? 'var(--scene-lit)' : 'var(--scene-line)'}
                    strokeWidth={selected === document.id ? 2.5 : 1}
                  />
                  <path d="M20 -84V-57H46" fill="var(--scene-block)" stroke="var(--scene-line)" />
                  <FileText x="-27" y="-66" size={26} color="var(--scene-label)" />
                  <path
                    d="M-26 -26H24M-26 -12H10"
                    stroke="var(--scene-line)"
                    strokeWidth="3"
                    opacity=".65"
                  />
                  <text y="69" className="board-value-caption">
                    {document.name.length > 23 ? `${document.name.slice(0, 22)}…` : document.name}
                  </text>
                  <text y="90" className="board-value-detail">
                    {t('documentAnswer.count', { count: document.quotes.length })}
                  </text>
                </g>
              </g>
            );
          })}
        </svg>
      </div>
      {pages > 1 && (
        <footer className="answer-board-footer">
          <span>{documents.length}</span>
          <div>
            <button
              type="button"
              disabled={!current}
              aria-label={t('explorer.board.previous')}
              onClick={() => setPage(current - 1)}
            >
              <ChevronLeft size={15} />
            </button>
            <small>
              {current + 1} / {pages}
            </small>
            <button
              type="button"
              disabled={current === pages - 1}
              aria-label={t('explorer.board.next')}
              onClick={() => setPage(current + 1)}
            >
              <ChevronRight size={15} />
            </button>
          </div>
        </footer>
      )}
    </section>
  );
}
