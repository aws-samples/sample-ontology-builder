import { keys } from '../../lib/query-keys';
import { useQuery } from '@tanstack/react-query';
import { FileText } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Dialog } from '../../components/Dialog';
import { LoadError } from '../../components/LoadError';
import { documentsApi } from '../../lib/documents';
import { DocumentViewer } from '../documents/DocumentViewer';
import { DocumentLoading } from '../documents/DocumentLoading';
import '../documents/documents.css';

/** Keep the analysis version in a citation: never replace missing old content with new content. */
export function documentReference(reference: string) {
  const match = /^document:([^#]+)#(?:analysis-([1-9]\d*)\/)?segment-(\d+)$/.exec(reference);
  if (!match) return null;
  const version = match[2] ? Number(match[2]) : undefined;
  const segment = Number(match[3]);
  if (!Number.isSafeInteger(segment) || (version !== undefined && !Number.isSafeInteger(version)))
    return null;
  return { documentId: match[1], version, segment };
}

export function ProposalEvidence({
  projectId,
  references,
}: {
  projectId: string;
  references: string[];
}) {
  const { t } = useTranslation('review');
  const [opened, setOpened] = useState<string | null>(null);
  return (
    <div className="proposal-evidence">
      <span>{t('evidenceLinks')}</span>
      <div className="proposal-evidence-links">
        {[...new Set(references)].map((reference, index) => {
          const parsed = documentReference(reference);
          return parsed ? (
            <button type="button" key={reference} onClick={() => setOpened(reference)}>
              <FileText size={14} aria-hidden="true" />
              {t('openDocumentEvidence', { number: index + 1, segment: parsed.segment + 1 })}
            </button>
          ) : (
            <code key={reference}>{reference}</code>
          );
        })}
      </div>
      <Dialog
        open={opened !== null}
        title={t('documentEvidence')}
        onClose={() => setOpened(null)}
        className="proposal-evidence-dialog"
      >
        {opened && <EvidenceDocument key={opened} projectId={projectId} reference={opened} />}
      </Dialog>
    </div>
  );
}

function EvidenceDocument({ projectId, reference }: { projectId: string; reference: string }) {
  const { t } = useTranslation('review');
  const parsed = documentReference(reference)!;
  const { documentId, version } = parsed;
  const [at, setAt] = useState(parsed.segment);
  const source = useQuery({
    queryKey: keys.documentPart(projectId, documentId, 'proposal-evidence', version ?? 'legacy'),
    queryFn: async () => {
      const [document, outline] = await Promise.all([
        documentsApi.get(projectId, documentId),
        documentsApi.outline(projectId, documentId, version),
      ]);
      return { document, outline };
    },
    retry: false,
  });
  const part = useQuery({
    queryKey: keys.documentPart(
      projectId,
      documentId,
      'proposal-evidence-segment',
      version ?? 'legacy',
      at,
    ),
    queryFn: () => documentsApi.segments(projectId, documentId, at, 1, version),
    enabled: !!source.data,
    retry: false,
  });
  if (source.isError)
    return <LoadError error={source.error} onRetry={() => void source.refetch()} />;
  if (part.isError) return <LoadError error={part.error} onRetry={() => void part.refetch()} />;
  if (!source.data || !part.data) return <DocumentLoading />;
  const { document, outline } = source.data;
  const segment = part.data?.segments.find((item) => item.index === at);
  return (
    <div className="proposal-evidence-content">
      <div className="proposal-evidence-meta">
        <strong>{document.name}</strong>
        <span>
          {version === undefined
            ? t('unversionedEvidence')
            : t('evidenceVersion', { version, segment: parsed.segment + 1 })}
        </span>
        {at !== parsed.segment && (
          <button type="button" onClick={() => setAt(parsed.segment)}>
            {t('backToEvidence')}
          </button>
        )}
      </div>
      {!segment ? (
        <p role="status">{t('evidenceMissing')}</p>
      ) : (
        <DocumentViewer
          projectId={projectId}
          documentId={documentId}
          outline={outline.items}
          at={at}
          segment={segment}
          mediaType={document.media_type}
          marks={[]}
          onGo={setAt}
          onPick={() => {}}
          version={version}
        />
      )}
    </div>
  );
}
