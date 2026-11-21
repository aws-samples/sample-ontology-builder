import { useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import { LoadError } from '../../components/LoadError';
import { type ChangeSet, type KnowledgeSnapshot } from '../../lib/knowledge';
import { request } from '../../lib/api';
import type { SourceNode } from '../../lib/source-knowledge';
import { ColumnsOfTable } from './edit-parts';

export function SourceMapping({
  projectId,
  node,
  snapshot,
  onClose,
}: {
  projectId: string;
  node: Pick<SourceNode, 'id' | 'concept' | 'page'> & {
    source: Pick<SourceNode['source'], 'document_id' | 'analysis_version'>;
  };
  snapshot: KnowledgeSnapshot;
  onClose: () => void;
}) {
  const { t } = useTranslation('concepts');
  const [existing, setExisting] = useState('');
  const [name, setName] = useState(node.concept);
  const [table, setTable] = useState('');
  const [columns, setColumns] = useState<string[]>([]);
  const save = useMutation({
    mutationFn: () => {
      const concept = existing || name;
      return request<ChangeSet>(
        `/projects/${encodeURIComponent(projectId)}/knowledge/source-graph/mapping`,
        {
          method: 'POST',
          body: JSON.stringify({
            document_id: node.source.document_id,
            analysis_version: node.source.analysis_version,
            page: node.page,
            node: node.id,
            concept,
            new_concept: !existing,
            table,
            columns,
            base_version: snapshot.version,
          }),
        },
      );
    },
  });
  const valid =
    existing ||
    (/^[a-z][a-z0-9_]{1,62}$/.test(name) &&
      !(snapshot.concepts ?? []).some((concept) => concept.name === name));
  return (
    <Dialog open title={t('sourceGraph.bind')} onClose={onClose} className="edit-dialog">
      <div className="edit-form">
        <p>{t('sourceGraph.bindHint')}</p>
        <label className="edit-field">
          <span>{t('sourceGraph.concept')}</span>
          <select value={existing} onChange={(event) => setExisting(event.target.value)}>
            <option value="">{t('sourceGraph.newConcept')}</option>
            {(snapshot.concepts ?? []).map((concept) => (
              <option key={concept.name} value={concept.name}>
                {concept.label}
              </option>
            ))}
          </select>
        </label>
        {!existing && (
          <label className="edit-field">
            <span>{t('sourceGraph.conceptId')}</span>
            <input value={name} onChange={(event) => setName(event.target.value)} />
          </label>
        )}
        <ColumnsOfTable
          tables={snapshot.tables}
          table={table}
          columns={columns}
          keySize={1}
          onTable={setTable}
          onColumns={setColumns}
        />
        {save.isError && <LoadError error={save.error} />}
        {save.isSuccess ? (
          <p role="status">{t('sourceGraph.mappingPrepared')}</p>
        ) : (
          <Button
            disabled={!valid || !table || !columns.length || save.isPending}
            onClick={() => save.mutate()}
          >
            {t('sourceGraph.prepareMapping')}
          </Button>
        )}
      </div>
    </Dialog>
  );
}
