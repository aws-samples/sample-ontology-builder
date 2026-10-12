import { ChevronDown } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { StageRail } from '../../components/StageRail';
import { sinceText, useNow } from '../../components/useNow';
import {
  documentProgress,
  stageLabel,
  type DocumentRecord,
  type DocumentStage,
} from '../../lib/documents';

const STAGES: DocumentStage[] = ['prepare', 'extract', 'resolve', 'summarize', 'index', 'publish'];

/**
 * A document being analysed, where its results would be: the stages as a rail, lit as far
 * as it has come, the pieces read so far as marks filling in, and how long it has been.
 * An analysis before stays in use until the new one is there, and can be looked at.
 */
export function DocumentWorking({
  doc,
  previous,
  showingPrevious,
  onShowPrevious,
}: {
  doc: DocumentRecord;
  /** Whether there is an analysis before this one. */
  previous: boolean;
  showingPrevious: boolean;
  onShowPrevious: () => void;
}) {
  const { t } = useTranslation('documents');
  const now = useNow(true);
  const at = Math.max(0, STAGES.indexOf(doc.step ?? doc.stage ?? 'prepare'));
  const reading = doc.stage === 'extract' && doc.segments > 0;
  return (
    <section className="document-working" aria-labelledby="document-working-title">
      <header>
        <h3 id="document-working-title">
          <span className="activity-dot" aria-hidden="true" />
          {t(previous ? 'working.again' : 'working.first')}
        </h3>
        {doc.started_at && (
          <span className="document-working-time">
            {t('working.elapsed', { time: sinceText(doc.started_at, now) })}
          </span>
        )}
      </header>
      <StageRail
        stations={STAGES.map(stageLabel)}
        at={at}
        // The pieces read are counted below, not said twice.
        said={reading ? stageLabel('extract') : documentProgress(doc)}
      />
      {reading && (
        <div className="document-working-pieces">
          <span>{t('working.pieces', { done: doc.extracted, count: doc.segments })}</span>
          {/* A mark for each piece, filled as it is read. */}
          <span className="document-working-units" aria-hidden="true">
            {Array.from({ length: Math.min(doc.segments, 120) }, (_, i) => (
              <i
                key={i}
                data-read={i < doc.extracted || undefined}
                style={{ ['--i' as string]: i }}
              />
            ))}
          </span>
        </div>
      )}
      <p className="document-working-note">
        {previous ? t('working.keptNote') : t('working.firstNote')}
      </p>
      {previous && (
        <button
          type="button"
          className="document-working-previous"
          aria-expanded={showingPrevious}
          onClick={onShowPrevious}
        >
          {t(showingPrevious ? 'working.hidePrevious' : 'working.showPrevious')}
          <ChevronDown size={14} aria-hidden="true" />
        </button>
      )}
    </section>
  );
}
