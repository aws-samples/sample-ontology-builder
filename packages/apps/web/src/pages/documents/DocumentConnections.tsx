import { useQuery } from '@tanstack/react-query';
import { ArrowUpRight } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { LoadError } from '../../components/LoadError';
import { projectGraphApi, type ConnectionReason } from '../../lib/project-graph';
import { keys } from '../../lib/query-keys';
import './document-connections.css';

/**
 * What a document is connected to, read off the project graph as the reader may see it:
 * the data its words were tied to, and the other documents naming the same data, things
 * or terms, those defining a term in other words first, both wordings side by side.
 */
export function DocumentConnections({
  projectId,
  documentId,
  onOpenDocument,
}: {
  projectId: string;
  documentId: string;
  /** Opens another document; without it, the documents are listed only. */
  onOpenDocument?: (documentId: string) => void;
}) {
  const { t } = useTranslation('documents');
  const read = useQuery({
    // Under the project graph: an identity decided or the graph refreshed reads it again.
    queryKey: [...keys.projectGraph(projectId), 'document', documentId],
    queryFn: ({ signal }) => projectGraphApi.documentConnections(projectId, documentId, signal),
  });
  if (read.isPending) return <p className="inspector-note">{t('connections.loading')}</p>;
  if (read.isError) return <LoadError error={read.error} onRetry={() => void read.refetch()} />;
  const { data, documents } = read.data;
  const names = new Map(documents.map((d) => [d.document_id, d.name]));
  if (!data.length && !documents.length)
    return <p className="inspector-note">{t('connections.none')}</p>;

  return (
    <div className="document-connections">
      {documents.length > 0 && (
        <section className="item-group" aria-labelledby={`${documentId}-connected-documents`}>
          <h5 id={`${documentId}-connected-documents`}>
            {t('connections.documentsTitle')}
            <span>{documents.length}</span>
          </h5>
          <p className="inspector-note">{t('connections.documentsLead')}</p>
          <ul className="item-list">
            {documents.map((doc) => (
              <li key={doc.document_id} className="item" data-differs={doc.differs || undefined}>
                <div className="connection-document">
                  {onOpenDocument ? (
                    <button
                      type="button"
                      className="connection-document-open"
                      aria-label={t('connections.open', { name: doc.name })}
                      onClick={() => onOpenDocument(doc.document_id)}
                    >
                      <strong>{doc.name}</strong>
                      <ArrowUpRight size={14} aria-hidden="true" />
                    </button>
                  ) : (
                    <strong>{doc.name}</strong>
                  )}
                  {doc.differs && <em className="tag warning">{t('connections.differs')}</em>}
                </div>
                <ul className="connection-reasons">
                  {doc.reasons.map((reason, i) => (
                    <Reason key={i} reason={reason} other={doc.name} />
                  ))}
                </ul>
              </li>
            ))}
          </ul>
        </section>
      )}
      {data.length > 0 && (
        <section className="item-group" aria-labelledby={`${documentId}-connected-data`}>
          <h5 id={`${documentId}-connected-data`}>
            {t('connections.dataTitle')}
            <span>{data.length}</span>
          </h5>
          <p className="inspector-note">{t('connections.dataLead')}</p>
          <ul className="item-list">
            {data.map((item) => (
              <li key={item.id} className="item">
                <div className="connection-data">
                  <span className="connection-data-head">
                    <em className="tag">{t(`connections.kind.${item.kind}`, item.kind)}</em>
                    <strong>{item.label}</strong>
                  </span>
                  {item.description && <small>{item.description}</small>}
                  {item.via.map((via) => (
                    <span key={`${via.own.id}:${via.relation}`} className="connection-via">
                      {t('connections.via', { own: via.own.label })}
                      {via.judgment === 'candidate' && (
                        <em className="tag">{t('connections.candidate')}</em>
                      )}
                      {via.evidence?.quote && via.evidence.quote !== via.own.label && (
                        <q>{via.evidence.quote}</q>
                      )}
                    </span>
                  ))}
                  {item.documents.length > 0 && (
                    <span
                      className="connection-also"
                      title={item.documents.map((id) => names.get(id) ?? id).join(', ')}
                    >
                      {t('connections.alsoIn', { count: item.documents.length })}
                    </span>
                  )}
                </div>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}

function Reason({ reason, other }: { reason: ConnectionReason; other: string }) {
  const { t } = useTranslation('documents');
  if (reason.kind === 'shared_data')
    return <li>{t('connections.reason.shared_data', { data: reason.data.label })}</li>;
  if (reason.kind === 'namesake')
    return (
      <li>{t(`connections.reason.namesake_${reason.judgment}`, { name: reason.own.label })}</li>
    );
  const [theirs] = reason.other;
  return (
    <li data-wording={reason.wording}>
      {t(`connections.reason.term_${reason.wording}`, { term: reason.own.label })}
      {reason.wording === 'different' && (
        <dl className="connection-compare">
          <div>
            <dt>{t('connections.thisDocument')}</dt>
            <dd>{reason.own.text}</dd>
          </div>
          <div>
            <dt>{t('connections.thatDocument', { name: other })}</dt>
            <dd>{theirs?.text}</dd>
          </div>
        </dl>
      )}
    </li>
  );
}
