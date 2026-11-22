import { Sparkles } from 'lucide-react';
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { Box, PageAnalysis, Segment } from '../../lib/documents';
import { usePageImage } from './page-image';

const FIGURES = ['chart', 'table', 'diagram', 'photo', 'screenshot', 'other'] as const;
type Figure = (typeof FIGURES)[number];
const figureKind = (kind: string): Figure =>
  (FIGURES as readonly string[]).includes(kind) ? (kind as Figure) : 'other';

/**
 * What the model read on the page as a whole: a summary, and each figure with its facts,
 * cut out of the page where the reading said it is (`pageUrl`), shown on the page asked.
 */
export function PageReading({
  analysis,
  pageUrl,
  onShowFigure,
  words = (_field, text) => text,
}: {
  analysis: PageAnalysis;
  pageUrl?: string;
  onShowFigure?: (box: Box) => void;
  /** Its words in the screen's language, as prepared with the document's analysis: by
   * field (document_type, purpose, summary, key/n, doubt/n). */
  words?: (field: string, text: string) => string;
}) {
  const { t } = useTranslation('documents');
  if (analysis.kind === 'blank' || analysis.kind === 'decorative') {
    return (
      <p className="page-reading-empty">
        <Sparkles size={13} aria-hidden="true" />
        {analysis.kind === 'blank' ? t('reading.blank') : t('reading.decorative')}
      </p>
    );
  }
  return (
    <aside className="page-reading" aria-label={t('reading.title')}>
      <h4>
        <Sparkles size={13} aria-hidden="true" />
        {t('reading.title')}
        {analysis.document_type && <em>{words('document_type', analysis.document_type)}</em>}
      </h4>
      {analysis.purpose && <p className="page-purpose">{words('purpose', analysis.purpose)}</p>}
      <p>{words('summary', analysis.summary)}</p>
      {!!analysis.checks?.length && (
        <details className="page-figure">
          <summary>{t('reading.checks', { count: analysis.checks.length })}</summary>
          {analysis.checks.map((check, index) => (
            <section key={index}>
              <strong>{check.question}</strong>
              <p>{check.answer}</p>
              {check.status !== 'read' && <small>{t('reading.checkIncomplete')}</small>}
            </section>
          ))}
        </details>
      )}
      {!!analysis.transcriptions?.length && (
        <section className="page-figure">
          <h5>{t('reading.transcriptions')}</h5>
          {analysis.transcriptions.map((reading, index) => (
            <blockquote key={index}>{reading.text}</blockquote>
          ))}
        </section>
      )}
      {(analysis.key_information?.length ?? 0) > 0 && (
        <section className="page-figure">
          <h5>{t('reading.keyInformation')}</h5>
          <ul>
            {analysis.key_information!.map((item, n) => (
              <li key={item}>{words(`key/${n}`, item)}</li>
            ))}
          </ul>
        </section>
      )}
      {analysis.figures.map((figure, i) => (
        <section key={i} className="page-figure">
          <h5>
            <em>{t(`figure.${figureKind(figure.kind)}`)}</em> {figure.title}
          </h5>
          {figure.box && pageUrl && (
            <button
              type="button"
              className="figure-crop-button"
              title={t('reading.figureOnPage')}
              onClick={() => onShowFigure?.(figure.box!)}
            >
              <FigureCrop
                url={pageUrl}
                box={figure.box}
                label={t('reading.figureCrop', { kind: t(`figure.${figureKind(figure.kind)}`) })}
              />
              <span>{t('reading.figureOnPage')}</span>
            </button>
          )}
          <p>{figure.description}</p>
          {figure.facts.length > 0 && (
            <ul>
              {figure.facts.map((fact) => (
                <li key={fact}>{fact}</li>
              ))}
            </ul>
          )}
        </section>
      ))}
      {(analysis.uncertainties?.length ?? 0) > 0 && (
        <section className="page-figure page-uncertain">
          <h5>{t('reading.uncertainties')}</h5>
          <ul>
            {analysis.uncertainties!.map((item, n) => (
              <li key={item}>{words(`doubt/${n}`, item)}</li>
            ))}
          </ul>
        </section>
      )}
    </aside>
  );
}

/** The page's reading, its figures cut out of the page's image. */
export function SegmentReading({
  projectId,
  documentId,
  segment,
  version,
  onShowFigure,
  words,
}: {
  projectId: string;
  documentId: string;
  segment: Segment;
  version?: number;
  onShowFigure?: (box: Box) => void;
  words?: (field: string, text: string) => string;
}) {
  const hasFigures = !!segment.analysis?.figures.some((f) => f.box);
  const page = usePageImage(
    projectId,
    documentId,
    segment.index,
    version,
    !!segment.image_key && hasFigures,
  );
  return (
    <PageReading
      analysis={segment.analysis!}
      pageUrl={page.data?.url}
      onShowFigure={onShowFigure}
      words={words}
    />
  );
}

/** A figure the reading found, cut out of its page: what the page shows there, as it is. */
export function FigureCrop({ url, box, label }: { url: string; box: Box; label: string }) {
  const [aspect, setAspect] = useState<number | null>(null);
  useEffect(() => {
    // A link changed before its image loaded: only the latest one sets the shape.
    let live = true;
    const image = new Image();
    image.onload = () => {
      if (live && image.naturalWidth)
        setAspect((image.naturalWidth * box.width) / (image.naturalHeight * box.height));
    };
    image.src = url;
    return () => {
      live = false;
      image.onload = null;
    };
  }, [url, box.width, box.height]);
  if (!aspect || !box.width || !box.height) return null;
  return (
    <span className="figure-crop" style={{ aspectRatio: aspect }} role="img" aria-label={label}>
      <img
        src={url}
        alt=""
        draggable={false}
        style={{
          width: `${100 / box.width}%`,
          left: `${(-box.left / box.width) * 100}%`,
          top: `${(-box.top / box.height) * 100}%`,
        }}
      />
    </span>
  );
}
