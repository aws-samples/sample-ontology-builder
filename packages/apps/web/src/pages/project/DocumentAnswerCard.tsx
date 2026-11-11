import { ChevronRight, ExternalLink, FileText } from 'lucide-react';
import { useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useParams } from 'react-router';
import { Dialog } from '../../components/Dialog';
import { ModelMarkdown } from '../../components/ModelMarkdown';
import { locale } from '../../i18n';
import type { DocumentPassage } from '../../lib/agentChat';
import { documentsApi } from '../../lib/documents';
import type { Question } from '../../lib/questions';
import { SaveReference } from '../evaluation/SaveReference';
import { newCheck } from '../evaluation/reference-form';
import { documentReferences, type DocumentReferenceSelection } from './document-references';
import './document-references.css';

/** A date the document says it was last changed (or was uploaded). */
function modified(value: string): string {
  if (!value) return '';
  const at = new Date(value);
  if (Number.isNaN(at.valueOf())) return value;
  return new Intl.DateTimeFormat(locale(), { dateStyle: 'medium' }).format(at);
}

function sourceUrl(value: string): string | undefined {
  try {
    const url = new URL(value);
    return ['http:', 'https:'].includes(url.protocol) ? url.href : undefined;
  } catch {
    return undefined;
  }
}

/** Original links are read only on request, through the same authorized file endpoint. */
export function OpenSource({
  passage,
  projectId,
}: {
  passage: DocumentPassage;
  projectId?: string;
}) {
  const { t } = useTranslation('project');
  const [opening, setOpening] = useState(false);
  const [failed, setFailed] = useState(false);
  const url = sourceUrl(passage.source_url);
  if (url)
    return (
      <a className="document-answer-open" href={url} target="_blank" rel="noopener noreferrer">
        <ExternalLink size={14} aria-hidden="true" />
        {t('documentAnswer.openPage')}
      </a>
    );
  if (!projectId) return null;
  return (
    <div className="document-reference-original">
      <button
        type="button"
        className="document-answer-open"
        disabled={opening}
        onClick={async () => {
          setOpening(true);
          setFailed(false);
          try {
            const file = await documentsApi.file(projectId, passage.document_id);
            const target = sourceUrl(file.url);
            if (!target) throw new Error('Source URL unavailable');
            window.open(target, '_blank', 'noopener,noreferrer');
          } catch {
            setFailed(true);
          } finally {
            setOpening(false);
          }
        }}
      >
        <ExternalLink size={14} aria-hidden="true" />
        {opening ? t('documentAnswer.opening') : t('documentAnswer.openOriginal')}
      </button>
      {failed && <span role="alert">{t('documentAnswer.openFailed')}</span>}
    </div>
  );
}

/** Compact references to documents, with only the selected document's saved excerpts open. */
export function DocumentAnswerCard({
  question,
  passages,
  projectId: given,
  canSave = false,
  selection,
  onExplore,
}: {
  question: Question;
  passages: DocumentPassage[];
  projectId?: string;
  /** An editor may keep the question and this answer as an evaluation reference. */
  canSave?: boolean;
  selection?: DocumentReferenceSelection;
  onExplore?: () => void;
}) {
  const { t } = useTranslation('project');
  const routed = useParams<{ projectId: string }>().projectId;
  const projectId = given ?? routed;
  const localDialogId = useId();
  const [localSelectedId, setLocalSelectedId] = useState<string | null>(null);
  const dialogId = selection?.dialogId ?? localDialogId;
  const selectedId = selection ? selection.selectedId : localSelectedId;
  const selectDocument = selection?.onSelect ?? setLocalSelectedId;
  const documents =
    selection?.documents ?? documentReferences(passages, t('documentAnswer.unnamed'));
  const selected = documents.find((document) => document.id === selectedId);
  const original =
    selected?.quotes.find((quote) => sourceUrl(quote.source_url)) ?? selected?.quotes[0];
  const date = modified(selected?.quotes.find((quote) => quote.last_modified)?.last_modified ?? '');
  const first = passages[0];
  const message = (question.answer?.message ?? '').slice(0, 16000);
  const unavailable =
    !first ||
    Boolean(question.withheld) ||
    Boolean(question.cancel_requested) ||
    ['failed', 'cancelled'].includes(question.status);
  // A later refresh restoring access must not reopen a dismissed source selection.
  if (!selection && localSelectedId && (unavailable || !selected)) setLocalSelectedId(null);
  if (unavailable) return null;
  return (
    <section
      className="qa-answer qa-card document-answer-card document-answer-compact"
      aria-label={t('documentAnswer.label')}
    >
      <header className="document-answer-head">
        <FileText size={15} aria-hidden="true" />
        <strong>{t('documentAnswer.title', { count: documents.length })}</strong>
        <span className="document-answer-chip">{t('documentAnswer.status')}</span>
      </header>
      <ol className="document-reference-list">
        {documents.map((document) => (
          <li key={document.id}>
            <button
              type="button"
              className="document-reference-button"
              aria-label={t('documentAnswer.openReference', {
                number: document.number,
                name: document.name,
              })}
              aria-haspopup="dialog"
              aria-controls={dialogId}
              aria-expanded={selected?.id === document.id}
              title={document.name}
              onClick={() => selectDocument(document.id)}
            >
              <span className="document-reference-number">[{document.number}]</span>
              <span className="document-reference-name">{document.name}</span>
              <ChevronRight size={13} aria-hidden="true" />
            </button>
          </li>
        ))}
      </ol>
      {onExplore && (
        <button type="button" className="answer-explorer-link" onClick={onExplore}>
          <FileText size={14} aria-hidden="true" />
          {t('explorer.exploreEvidence')}
        </button>
      )}
      {canSave && projectId && message && (
        <div className="document-reference-actions" role="group" aria-label={t('answer.actions')}>
          <SaveReference
            projectId={projectId}
            question={question}
            seed={{
              origin_document: first.document_id,
              source_location: [first.path, first.section].filter(Boolean).join(' · '),
              checks: [newCheck('status'), { ...newCheck('semantic'), value: message }],
            }}
          />
        </div>
      )}
      <Dialog
        id={dialogId}
        open={Boolean(selected)}
        title={t('documentAnswer.citedTitle')}
        onClose={() => selectDocument(null)}
        className="document-reference-dialog"
      >
        {selected && (
          <>
            <div className="document-reference-overview">
              <span className="document-reference-badge">[{selected.number}]</span>
              <div>
                <h3>{selected.name}</h3>
                <div className="document-reference-meta">
                  <span>{t('documentAnswer.status')}</span>
                  <span>{t('documentAnswer.count', { count: selected.quotes.length })}</span>
                  {date && <span>{t('documentAnswer.modified', { date })}</span>}
                </div>
              </div>
            </div>
            <div
              key={selected.id}
              className="document-reference-scroll"
              tabIndex={0}
              aria-label={t('documentAnswer.citedTitle')}
            >
              <ol className="document-reference-quotes">
                {selected.quotes.map((quote, index) => (
                  <li key={`${quote.segment ?? ''}:${index}`}>
                    <div className="document-reference-location">
                      <strong>{t('documentAnswer.passageNumber', { number: index + 1 })}</strong>
                      {quote.section && <span>{quote.section}</span>}
                      {quote.page != null && (
                        <span>{t('documentAnswer.page', { page: quote.page })}</span>
                      )}
                    </div>
                    <blockquote className="document-reference-markdown">
                      <ModelMarkdown text={quote.text} />
                    </blockquote>
                    <p className="document-reference-provenance">
                      {[
                        quote.path,
                        quote.segment != null &&
                          t('documentAnswer.segment', { segment: quote.segment + 1 }),
                        t(`documentAnswer.via.${quote.via}`),
                      ]
                        .filter(Boolean)
                        .join(' · ')}
                    </p>
                  </li>
                ))}
              </ol>
            </div>
            <footer className="document-reference-footer">
              <p>{t('documentAnswer.excerptsOnly')}</p>
              {original && (
                <OpenSource key={selected.id} passage={original} projectId={projectId} />
              )}
            </footer>
          </>
        )}
      </Dialog>
    </section>
  );
}
