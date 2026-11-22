import { useQuery } from '@tanstack/react-query';
import { ArrowUpRight } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { LoadError } from '../../components/LoadError';
import { reasonText } from '../../lib/definition-reasons';
import { briefText, formsText, projectGraphApi, type DataReason } from '../../lib/project-graph';
import { keys } from '../../lib/query-keys';
import '../documents/document-connections.css';

/**
 * The documents about one table or metric, read off the project graph as the reader may
 * see it (the other direction of a document's connections): those describing it or
 * dealing with its rows, and of a metric those defining its words, with how each
 * definition compared with it, one defined otherwise first.
 */
export function DataDocuments({
  projectId,
  of,
  onOpenDocument,
}: {
  projectId: string;
  of: { table: string } | { metric: string };
  onOpenDocument: (documentId: string) => void;
}) {
  const { t } = useTranslation('sources');
  const metric = 'metric' in of;
  const read = useQuery({
    queryKey: [...keys.projectGraph(projectId), 'data', of],
    queryFn: ({ signal }) => projectGraphApi.dataConnections(projectId, of, signal),
  });
  if (read.isPending) return <p className="inspector-note">{t('dataDocuments.loading')}</p>;
  if (read.isError) return <LoadError error={read.error} onRetry={() => void read.refetch()} />;
  const { documents } = read.data;
  if (!documents.length)
    return (
      <p className="inspector-note">
        {t(metric ? 'dataDocuments.noneMetric' : 'dataDocuments.noneTable')}
      </p>
    );
  return (
    <div className="document-connections">
      {!metric && <p className="inspector-note">{t('dataDocuments.tableLead')}</p>}
      <ul className="item-list">
        {documents.map((doc) => {
          const differs = doc.compared?.some((c) => c.verdict === 'different');
          return (
            <li key={doc.document_id} className="item" data-differs={differs || undefined}>
              <div className="connection-document">
                <button
                  type="button"
                  className="connection-document-open"
                  aria-label={t('dataDocuments.open', { name: doc.name })}
                  onClick={() => onOpenDocument(doc.document_id)}
                >
                  <strong>{doc.name}</strong>
                  <ArrowUpRight size={14} aria-hidden="true" />
                </button>
              </div>
              <ul className="connection-reasons">
                {doc.compared?.map((c) => (
                  <li key={c.word + c.meaning} data-verdict={c.verdict}>
                    <span className="connection-verdict">
                      <em className={`tag${c.verdict === 'different' ? ' warning' : ''}`}>
                        {t(`dataDocuments.verdict.${c.verdict}`)}
                      </em>
                      {formsText(c, { label: c.word }).label}
                    </span>
                    <small>
                      {formsText(c, { label: c.word, description: c.meaning }).description}
                    </small>
                    {c.reason && <small>{reasonText(c.reason)}</small>}
                  </li>
                ))}
                {!doc.compared?.length && doc.reasons.map((r, i) => <Reason key={i} reason={r} />)}
              </ul>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

function Reason({ reason }: { reason: DataReason }) {
  const { t } = useTranslation('sources');
  return (
    <li>
      {t(`dataDocuments.reason.${reason.kind}`, {
        data: reason.data ? briefText(reason.data).label : '',
        own: reason.own ? briefText(reason.own).label : '',
      })}
      {reason.kind === 'term' && reason.own && briefText(reason.own).text && (
        <small>{briefText(reason.own).text}</small>
      )}
      {reason.evidence?.quote && reason.kind !== 'term' && <q>{reason.evidence.quote}</q>}
    </li>
  );
}
