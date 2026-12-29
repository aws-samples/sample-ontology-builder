import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { ArrowUpRight } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { LoadError } from '../../components/LoadError';
import { locale } from '../../i18n';
import { reasonText } from '../../lib/definition-reasons';
import {
  briefText,
  formsText,
  projectGraphApi,
  type ConnectionReason,
  type WeightChoice,
  type WeightQuestion,
  type DefinitionCompared,
  type DocumentConnections as Connections,
} from '../../lib/project-graph';
import { keys } from '../../lib/query-keys';
import './document-connections.css';

/**
 * What a document is connected to, read off the project graph as the reader may see it:
 * the other documents naming the same data, things or terms (a term worded otherwise
 * first, both wordings side by side, its meaning compared on asking), its definitions as
 * compared with the data's metrics, and the data its words were tied to.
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
  const language = locale();
  // Under the project graph: an identity decided or the graph refreshed reads it again.
  const key = [...keys.projectGraph(projectId), 'document', documentId, language];
  const read = useQuery({
    queryKey: key,
    queryFn: ({ signal }) =>
      projectGraphApi.documentConnections(projectId, documentId, language, signal),
  });
  if (read.isPending) return <p className="inspector-note">{t('connections.loading')}</p>;
  if (read.isError) return <LoadError error={read.error} onRetry={() => void read.refetch()} />;
  const { data, documents, metrics = [], calculation_review: review = [] } = read.data;
  const names = new Map(documents.map((d) => [d.document_id, d.name]));
  if (!data.length && !documents.length && !metrics.length && !review.length)
    return <p className="inspector-note">{t('connections.none')}</p>;

  return (
    <div className="document-connections">
      {review.length > 0 && (
        <section className="item-group" aria-labelledby={`${documentId}-calculation-review`}>
          <h5 id={`${documentId}-calculation-review`}>{t('connections.reviewTitle')}</h5>
          <p className="inspector-note">{t('connections.reviewLead')}</p>
          <ul className="item-list">
            {review.map(({ word, quote, questions }, index) => (
              <li className="item" key={index}>
                <div className="connection-data">
                  <strong>{word}</strong>
                  {quote && <small>{quote}</small>}
                  {questions.map((q, i) =>
                    q.kind === 'missing' ? (
                      <p key={i}>{q.ask}</p>
                    ) : q.kind === 'example_apart' ? (
                      <p key={i}>
                        {t('connections.exampleApart', {
                          word,
                          by_rule: q.by_rule,
                          written: q.written,
                        })}
                      </p>
                    ) : (
                      <WeightEditor
                        key={q.token ?? i}
                        question={q}
                        project={projectId}
                        document={documentId}
                      />
                    ),
                  )}
                </div>
              </li>
            ))}
          </ul>
        </section>
      )}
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
                    <Reason
                      key={i}
                      reason={reason}
                      other={doc.name}
                      ask={{ projectId, documentId, other: doc.document_id, language, key }}
                    />
                  ))}
                </ul>
              </li>
            ))}
          </ul>
        </section>
      )}
      {metrics.length > 0 && (
        <section className="item-group" aria-labelledby={`${documentId}-compared-metrics`}>
          <h5 id={`${documentId}-compared-metrics`}>
            {t('connections.metricsTitle')}
            <span>{metrics.length}</span>
          </h5>
          <p className="inspector-note">{t('connections.metricsLead')}</p>
          <ul className="item-list">
            {metrics.map((definition) => (
              <Compared key={definition.word + definition.meaning} definition={definition} />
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
                    <strong>{briefText(item).label}</strong>
                  </span>
                  {briefText({ ...item, text: item.description }).text && (
                    <small>{briefText({ ...item, text: item.description }).text}</small>
                  )}
                  {item.via.map((via) => (
                    <span key={`${via.own.id}:${via.relation}`} className="connection-via">
                      {t('connections.via', { own: briefText(via.own).label })}
                      {via.judgment === 'candidate' && (
                        <em className="tag">{t('connections.candidate')}</em>
                      )}
                      {via.evidence?.quote && via.evidence.quote !== briefText(via.own).label && (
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

function WeightEditor({
  question: q,
  project,
  document,
}: {
  question: WeightQuestion;
  project: string;
  document: string;
}) {
  const { t } = useTranslation('documents');
  const client = useQueryClient();
  const [choice, setChoice] = useState<WeightChoice | ''>('');
  const queryKey = [...keys.projectGraph(project), 'document', document];
  const save = useMutation({
    mutationFn: (body: { candidate: string; token: string; choice: WeightChoice }) =>
      projectGraphApi.decideWeight(project, document, body),
    onSuccess: () => client.invalidateQueries({ queryKey }),
  });
  const { candidate, token } = q;
  const ask = t('connections.repeatWeight', { subject: q.subject, group: q.group });
  if (!candidate || !token) return <p>{ask}</p>;
  return (
    <fieldset className="connection-weight" disabled={save.isPending || save.isSuccess}>
      <legend>{ask}</legend>
      <small>
        {q.current
          ? t('connections.currentWeight', { choice: t(`connections.weight.${q.current}`) })
          : q.previous
            ? t('connections.previousWeight', { choice: t(`connections.weight.${q.previous}`) })
            : t('connections.weightScope')}
      </small>
      <div>
        <select
          aria-label={ask}
          value={choice}
          onChange={(event) => setChoice(event.target.value as WeightChoice | '')}
        >
          <option value="">{t('connections.chooseWeight')}</option>
          {q.current !== 'once' && <option value="once">{t('connections.weight.once')}</option>}
          {q.current !== 'each' && <option value="each">{t('connections.weight.each')}</option>}
          {(q.current || q.previous) && (
            <option value="clear">{t('connections.weight.clear')}</option>
          )}
        </select>
        <button
          type="button"
          className="connection-ask"
          disabled={!choice || save.isError}
          onClick={() => choice && save.mutate({ candidate, token, choice })}
        >
          {t('connections.applyWeight')}
        </button>
      </div>
      {save.isError && (
        <div role="alert">
          {t('connections.weightError')}
          <button
            type="button"
            className="connection-ask"
            onClick={async () => {
              await client.invalidateQueries({ queryKey });
              save.reset();
              setChoice('');
            }}
          >
            {t('connections.reloadWeight')}
          </button>
        </div>
      )}
    </fieldset>
  );
}

/** A definition of the document beside the data's metrics of its word: each verdict. */
function Compared({ definition }: { definition: DefinitionCompared }) {
  const { t } = useTranslation('documents');
  const differs = definition.compared.some((c) => c.verdict === 'different');
  const said = formsText(definition, {
    label: definition.word,
    description: definition.meaning,
  });
  return (
    <li className="item" data-differs={differs || undefined}>
      <div className="connection-data">
        <span className="connection-data-head">
          <strong>{said.label}</strong>
          {definition.status !== 'open' && (
            <em className="tag">{t(`connections.status.${definition.status}`)}</em>
          )}
        </span>
        <small>{said.description}</small>
        <ul className="connection-reasons">
          {definition.compared.map((c) => (
            <li key={c.metric} data-verdict={c.verdict}>
              <span className="connection-verdict">
                <em className={`tag${c.verdict === 'different' ? ' warning' : ''}`}>
                  {t(`connections.verdict.${c.verdict}`)}
                </em>
                {formsText(c, { label: c.label }).label}
              </span>
              {c.reason && <small>{reasonText(c.reason)}</small>}
            </li>
          ))}
          {definition.terms.map((term) => (
            <li key={term} data-verdict="different">
              <span className="connection-verdict">
                <em className="tag warning">{t('connections.verdict.term')}</em>
                {term}
              </span>
            </li>
          ))}
        </ul>
      </div>
    </li>
  );
}

function Reason({
  reason,
  other,
  ask,
}: {
  reason: ConnectionReason;
  other: string;
  ask: {
    projectId: string;
    documentId: string;
    other: string;
    language: string;
    key: readonly unknown[];
  };
}) {
  const { t } = useTranslation('documents');
  const queryClient = useQueryClient();
  const compare = useMutation({
    mutationFn: () =>
      projectGraphApi.compareMeaning(ask.projectId, ask.documentId, {
        other: ask.other,
        term: reason.kind === 'term' ? reason.own.label : '',
        language: ask.language,
        ...(reason.kind === 'term' && { own: reason.own.id, theirs: reason.other[0]?.id ?? '' }),
      }),
    onSuccess: ({ meaning }) =>
      queryClient.setQueryData<Connections>(ask.key, (held) =>
        held
          ? {
              ...held,
              documents: held.documents.map((d) =>
                d.document_id !== ask.other
                  ? d
                  : {
                      ...d,
                      reasons: d.reasons.map((r) =>
                        r.kind === 'term' &&
                        reason.kind === 'term' &&
                        r.own.id === reason.own.id &&
                        r.other[0]?.id === reason.other[0]?.id
                          ? { ...r, meaning }
                          : r,
                      ),
                    },
              ),
            }
          : held,
      ),
  });
  if (reason.kind === 'shared_data')
    return <li>{t('connections.reason.shared_data', { data: briefText(reason.data).label })}</li>;
  if (reason.kind === 'namesake')
    return (
      <li>
        {t(`connections.reason.namesake_${reason.judgment}`, { name: briefText(reason.own).label })}
      </li>
    );
  const [theirs] = reason.other;
  return (
    <li data-wording={reason.wording}>
      {t(`connections.reason.term_${reason.wording}`, { term: briefText(reason.own).label })}
      {reason.wording === 'different' && (
        <>
          <dl className="connection-compare">
            <div>
              <dt>{t('connections.thisDocument')}</dt>
              <dd>{briefText(reason.own).text}</dd>
            </div>
            <div>
              <dt>{t('connections.thatDocument', { name: other })}</dt>
              <dd>{theirs ? briefText(theirs).text : ''}</dd>
            </div>
          </dl>
          {reason.meaning ? (
            <p className="connection-meaning" data-verdict={reason.meaning.verdict}>
              <em className={`tag${reason.meaning.verdict === 'different' ? ' warning' : ''}`}>
                {t(`connections.meaning.${reason.meaning.verdict}`)}
              </em>
              {reason.meaning.reason}
            </p>
          ) : (
            <button
              type="button"
              className="connection-ask"
              disabled={compare.isPending}
              onClick={() => compare.mutate()}
            >
              {compare.isPending ? t('connections.comparing') : t('connections.compare')}
            </button>
          )}
          {compare.isError && <span role="alert">{t('connections.compareFailed')}</span>}
        </>
      )}
    </li>
  );
}
