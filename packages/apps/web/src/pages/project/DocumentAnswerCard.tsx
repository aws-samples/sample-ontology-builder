import { ExternalLink, FileText, ListTree, PanelRightOpen } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useParams } from 'react-router';
import { Dialog } from '../../components/Dialog';
import { locale } from '../../i18n';
import type { DocumentPassage } from '../../lib/agentChat';
import { documentsApi } from '../../lib/documents';
import type { Question } from '../../lib/questions';
import { SaveReference } from '../evaluation/SaveReference';
import { newCheck } from '../evaluation/reference-form';

/** Words enough to recognise a passage by, cut at a word. */
const EXCERPT = 220;

export function excerpt(text: string, limit = EXCERPT): string {
  const flat = text.replace(/\s+/g, ' ').trim();
  if (flat.length <= limit) return flat;
  const cut = flat.slice(0, limit);
  const space = cut.lastIndexOf(' ');
  return `${space > limit * 0.6 ? cut.slice(0, space) : cut}…`;
}

/** A date the document says it was last changed (or was uploaded), in the reader's words. */
function modified(value: string): string {
  if (!value) return '';
  const at = new Date(value);
  if (Number.isNaN(at.valueOf())) return value;
  return new Intl.DateTimeFormat(locale(), { dateStyle: 'medium' }).format(at);
}

/** Where a passage sits: its document, section and when the document last changed. */
function Where({ passage }: { passage: DocumentPassage }) {
  const { t } = useTranslation('project');
  const date = modified(passage.last_modified);
  return (
    <p className="document-answer-where">
      <strong>{passage.document_name || t('documentAnswer.unnamed')}</strong>
      {passage.section && <span>{passage.section}</span>}
      {passage.page != null && <span>{t('documentAnswer.page', { page: passage.page })}</span>}
      {date && <time dateTime={passage.last_modified}>{date}</time>}
    </p>
  );
}

/** Opens what the passage was read from: the web page it came from, else the original file. */
function OpenSource({ passage, projectId }: { passage: DocumentPassage; projectId?: string }) {
  const { t } = useTranslation('project');
  if (passage.source_url)
    return (
      <a
        className="document-answer-open"
        href={passage.source_url}
        target="_blank"
        rel="noopener noreferrer"
      >
        <ExternalLink size={12} aria-hidden="true" />
        {t('documentAnswer.openPage')}
      </a>
    );
  if (!projectId) return null;
  return (
    <button
      type="button"
      className="document-answer-open"
      onClick={() =>
        void documentsApi
          .file(projectId, passage.document_id)
          .then((file) => window.open(file.url, '_blank', 'noopener'))
      }
    >
      <ExternalLink size={12} aria-hidden="true" />
      {t('documentAnswer.openOriginal')}
    </button>
  );
}

/** How each passage was read: which document, where in it, and by which read. */
function Basis({ passages }: { passages: DocumentPassage[] }) {
  const { t } = useTranslation('project');
  const [open, setOpen] = useState(false);
  return (
    <div className="answer-evidence">
      <button type="button" aria-haspopup="dialog" onClick={() => setOpen(true)}>
        <ListTree size={14} aria-hidden="true" />
        <strong className="answer-evidence-label">{t('evidence.button')}</strong>
      </button>
      <Dialog
        open={open}
        title={t('documentAnswer.basisTitle')}
        onClose={() => setOpen(false)}
        className="evidence-dialog"
      >
        <dl className="document-answer-basis">
          {passages.map((p, i) => (
            <div key={`${p.document_id}:${p.segment ?? i}`}>
              <dt>{p.document_name || t('documentAnswer.unnamed')}</dt>
              <dd>
                {[
                  p.path,
                  p.section,
                  p.segment != null && t('documentAnswer.segment', { segment: p.segment + 1 }),
                  t(`documentAnswer.via.${p.via}`),
                ]
                  .filter(Boolean)
                  .join(' · ')}
              </dd>
            </div>
          ))}
        </dl>
      </Dialog>
    </div>
  );
}

/**
 * The card under an agent's answer drawn from documents: the passages it cites, each
 * where it is and a few of its words, its status said (document-based, not approved),
 * and the passages in full on demand. Like a data answer's card, its basis is shown
 * beside it; it carries no SQL, so it is no example to answer with (verify needs SQL).
 */
export function DocumentAnswerCard({
  question,
  passages,
  projectId: given,
  canSave = false,
}: {
  question: Question;
  passages: DocumentPassage[];
  projectId?: string;
  /** An editor may keep the question and this answer as an evaluation reference. */
  canSave?: boolean;
}) {
  const { t } = useTranslation('project');
  const routed = useParams<{ projectId: string }>().projectId;
  const projectId = given ?? routed;
  const [full, setFull] = useState(false);
  const documents = new Set(passages.map((p) => p.document_id)).size;
  const first = passages[0];
  const message = (question.answer?.message ?? '').slice(0, 16000);
  return (
    <section
      className="qa-answer qa-card document-answer-card"
      aria-label={t('documentAnswer.label')}
    >
      <header className="document-answer-head">
        <FileText size={15} aria-hidden="true" />
        <strong>{t('documentAnswer.title', { count: documents })}</strong>
        <span className="document-answer-chip">{t('documentAnswer.status')}</span>
      </header>
      <ul className="document-answer-passages">
        {passages.map((p, i) => (
          <li key={`${p.document_id}:${p.segment ?? i}`} style={{ ['--i' as string]: i }}>
            <Where passage={p} />
            <blockquote>{excerpt(p.text)}</blockquote>
            <OpenSource passage={p} projectId={projectId} />
          </li>
        ))}
      </ul>
      <footer className="answer-footer">
        <div className="answer-context" role="group" aria-label={t('answer.information')}>
          <div className="answer-context-links">
            <Basis passages={passages} />
          </div>
          <span className="answer-context-version">
            {t('documentAnswer.count', { count: passages.length })}
          </span>
        </div>
        <div className="answer-actions" role="group" aria-label={t('answer.actions')}>
          <button type="button" className="answer-open-desk" onClick={() => setFull(true)}>
            <PanelRightOpen size={14} aria-hidden="true" />
            {t('desk.open')}
          </button>
          {canSave && projectId && message && (
            <SaveReference
              projectId={projectId}
              question={question}
              seed={{
                origin_document: first.document_id,
                source_location: [first.path, first.section].filter(Boolean).join(' · '),
                checks: [newCheck('status'), { ...newCheck('semantic'), value: message }],
              }}
            />
          )}
        </div>
      </footer>
      <Dialog
        open={full}
        title={t('documentAnswer.fullTitle')}
        onClose={() => setFull(false)}
        className="evidence-dialog"
      >
        <ol className="document-answer-full">
          {passages.map((p, i) => (
            <li key={`${p.document_id}:${p.segment ?? i}`}>
              <Where passage={p} />
              <blockquote>{p.text}</blockquote>
              <OpenSource passage={p} projectId={projectId} />
            </li>
          ))}
        </ol>
      </Dialog>
    </section>
  );
}
