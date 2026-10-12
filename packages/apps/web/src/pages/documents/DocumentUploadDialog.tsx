import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Upload } from 'lucide-react';
import { useRef, useState, type DragEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import { documentsApi } from '../../lib/documents';
import { keys } from '../../lib/query-keys';

const ACCEPT = [
  '.pdf',
  '.docx',
  '.doc',
  '.pptx',
  '.ppt',
  '.xlsx',
  '.xls',
  '.md',
  '.txt',
  '.html',
  '.htm',
  '.png',
  '.jpg',
  '.jpeg',
  '.mp3',
  '.wav',
  '.m4a',
  '.mp4',
  '.mov',
].join(',');

/**
 * Adding documents, as connecting a database: drop or choose files; each uploads with
 * its progress, and the dialog closes once all are in (their analysis goes on in the list).
 */
export function DocumentUploadDialog({
  projectId,
  open,
  onClose,
}: {
  projectId: string;
  open: boolean;
  onClose: () => void;
}) {
  const { t } = useTranslation('documents');
  const queryClient = useQueryClient();
  const [progress, setProgress] = useState<Record<string, number>>({});
  const [dragging, setDragging] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const upload = useMutation({
    mutationFn: (files: File[]) =>
      documentsApi.upload(projectId, files, (name, fraction) =>
        setProgress((current) => ({ ...current, [name]: fraction })),
      ),
    onSuccess: () => close(),
    onSettled: () => {
      setProgress({});
      void queryClient.invalidateQueries({ queryKey: keys.documents(projectId) });
    },
  });
  const send = (files: FileList | null) => {
    if (files?.length) upload.mutate([...files]);
  };
  function close() {
    upload.reset();
    setDragging(false);
    onClose();
  }

  return (
    <Dialog open={open} title={t('upload.title')} onClose={close}>
      <div className="document-upload">
        <div
          className="document-drop"
          data-dragging={dragging}
          onDragOver={(event: DragEvent) => {
            event.preventDefault();
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={(event: DragEvent) => {
            event.preventDefault();
            setDragging(false);
            send(event.dataTransfer.files);
          }}
        >
          <Upload size={20} aria-hidden="true" />
          <span>
            <strong>{t('list.dropTitle')}</strong>
            <small>{t('list.dropFormats')}</small>
          </span>
          <Button
            variant="secondary"
            disabled={upload.isPending}
            onClick={() => input.current?.click()}
          >
            {t('list.chooseFiles')}
          </Button>
          <input
            ref={input}
            type="file"
            multiple
            accept={ACCEPT}
            hidden
            aria-label={t('list.filesToUpload')}
            onChange={(event) => {
              send(event.target.files);
              event.target.value = '';
            }}
          />
        </div>
        {Object.keys(progress).length > 0 && (
          <ul className="document-uploads" aria-label={t('list.uploading')}>
            {Object.entries(progress).map(([name, fraction]) => (
              <li key={name}>
                <span>{name}</span>
                <span className="coverage-bar" aria-hidden="true">
                  <span style={{ width: `${Math.round(fraction * 100)}%` }} />
                </span>
                <small>{Math.round(fraction * 100)}%</small>
              </li>
            ))}
          </ul>
        )}
        {upload.isError && (
          <p className="form-error" role="alert">
            {upload.error.message}
          </p>
        )}
        <p className="field-hint">{t('upload.hint')}</p>
      </div>
    </Dialog>
  );
}
