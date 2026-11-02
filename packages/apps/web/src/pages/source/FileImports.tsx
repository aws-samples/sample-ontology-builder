import { useMutation, useQueryClient } from '@tanstack/react-query';
import { RefreshCw, Trash2 } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { jobError } from '../../lib/jobs';
import { keys } from '../../lib/query-keys';
import { fileApi, fileUploadsEnabled, type Source } from '../../lib/sources';

export function FileImports({
  projectId,
  source,
  canEdit,
}: {
  projectId: string;
  source: Extract<Source, { kind: 'file_upload' }>;
  canEdit: boolean;
}) {
  const { t } = useTranslation('sources');
  const cache = useQueryClient();
  const refresh = () => cache.invalidateQueries({ queryKey: keys.sources(projectId) });
  const remove = useMutation({
    mutationFn: (uploadId: string) => fileApi.deleteFile(projectId, source.id, uploadId),
    onSettled: refresh,
  });
  const retry = useMutation({
    mutationFn: () => fileApi.retry(projectId, source.id),
    onSettled: refresh,
  });
  const files = [...new Set(source.config.tables.map((table) => table.upload_id))].map((id) => {
    const tables = source.config.tables.filter((table) => table.upload_id === id);
    return {
      id,
      name: tables[0].file_name,
      tables,
      status: tables.some((table) => table.status === 'importing')
        ? 'importing'
        : tables.some((table) => table.status === 'failed')
          ? 'failed'
          : 'ready',
    };
  });
  const failed = files.filter((file) => file.status === 'failed').length;
  return (
    <section className="csv-imports">
      <header className="csv-imports-head">
        <h2>
          {t('detail.files')} <span>{files.length}</span>
        </h2>
        {canEdit && fileUploadsEnabled() && !!failed && source.status !== 'importing' && (
          <Button variant="secondary" disabled={retry.isPending} onClick={() => retry.mutate()}>
            <RefreshCw size={15} aria-hidden="true" />
            {t('detail.retryFailed', { count: failed })}
          </Button>
        )}
      </header>
      <ul>
        {files.map((file) => (
          <li key={file.id} data-status={file.status}>
            <span>
              <strong>{file.name}</strong>
              <small>{file.tables.map((table) => table.table_name).join(' · ')}</small>
            </span>
            <span className="csv-import-status">
              {t(
                file.status === 'ready'
                  ? 'detail.imported'
                  : file.status === 'failed'
                    ? 'detail.importFailed'
                    : 'detail.importing',
              )}
            </span>
            {canEdit && source.status !== 'importing' && (
              <button
                type="button"
                className="csv-remove"
                disabled={remove.isPending}
                aria-label={t('files.remove', { file: file.name })}
                onClick={() => {
                  if (
                    window.confirm(
                      t('files.confirmRemove', { file: file.name, count: file.tables.length }),
                    )
                  )
                    remove.mutate(file.id);
                }}
              >
                <Trash2 size={15} aria-hidden="true" />
              </button>
            )}
            {[...new Set(file.tables.map((table) => table.error).filter(Boolean))].map((error) => (
              <p key={error} className="csv-import-error">
                {jobError(error)}
              </p>
            ))}
          </li>
        ))}
      </ul>
      {(remove.isError || retry.isError) && (
        <p className="form-error" role="alert">
          {remove.error?.message ?? retry.error?.message}
        </p>
      )}
    </section>
  );
}
