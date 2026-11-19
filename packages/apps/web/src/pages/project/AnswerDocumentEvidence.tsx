import { useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { ModelMarkdown } from '../../components/ModelMarkdown';
import type { DocumentPassage } from '../../lib/agentChat';
import type { Question } from '../../lib/questions';
import { documentReferences } from './document-references';
import { OpenSource } from './DocumentAnswerCard';
import { AnswerDocumentBoard } from './AnswerDocumentBoard';
import { ProgressSection } from './ProgressTimeline';

/** Citation links are provenance, not invented ontology relationships between claims. */
export function AnswerDocumentEvidence({
  question,
  passages,
  projectId,
  progress,
}: {
  question: Question;
  passages: DocumentPassage[];
  projectId?: string;
  /** How the turn that wrote the answer went, step by step: heads the evidence. */
  progress?: ReactNode;
}) {
  const { t } = useTranslation('project');
  const documents = documentReferences(passages, t('documentAnswer.unnamed'));
  const [selected, setSelected] = useState<string>();
  const active = documents.find((document) => document.id === selected);
  return (
    <div className="answer-explorer-body answer-document-evidence">
      {progress && <ProgressSection>{progress}</ProgressSection>}
      <AnswerDocumentBoard documents={documents} selected={selected} onSelect={setSelected} />
      {active && (
        <section className="answer-citation-detail" aria-label={t('documentAnswer.citedTitle')}>
          <h3>{active.name}</h3>
          {active.quotes.map((quote, index) => (
            <article key={`${quote.segment}:${index}`}>
              <small>
                {[
                  quote.path,
                  quote.section,
                  quote.page != null ? `${t('explorer.page')} ${quote.page}` : '',
                ]
                  .filter(Boolean)
                  .join(' · ')}
              </small>
              <blockquote>
                <ModelMarkdown text={quote.text} />
              </blockquote>
              <OpenSource passage={quote} projectId={projectId} />
            </article>
          ))}
        </section>
      )}
      {question.answer?.message && (
        <details className="answer-citation-answer">
          <summary>{t('explorer.thisAnswer')}</summary>
          <ModelMarkdown text={question.answer.message} />
        </details>
      )}
    </div>
  );
}
