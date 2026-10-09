import { Check, FileText, UploadCloud, X } from 'lucide-react';
import { useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import { locale } from '../../i18n';
import type { RegistrationSession } from '../../lib/evaluation-imports';

const FORMATS = ['xlsx', 'csv', 'tsv', 'pdf', 'docx', 'txt', 'md'];
const MIB = 1024 ** 2;
const fileKey = (file: File) => `${file.name}:${file.size}:${file.lastModified}`;

export function RegistrationFilesDialog({
  initialFiles,
  existing,
  busy,
  onClose,
  onPrepare,
}: {
  initialFiles: File[];
  existing: RegistrationSession['files'];
  busy: boolean;
  onClose: () => void;
  onPrepare: (files: File[]) => void;
}) {
  const { t } = useTranslation('evaluation');
  const input = useRef<HTMLInputElement>(null);
  const [files, setFiles] = useState(initialFiles);
  const [dragging, setDragging] = useState(false);
  const add = (next: File[]) =>
    setFiles((current) => [
      ...new Map([...current, ...next].map((file) => [fileKey(file), file])).values(),
    ]);
  const invalid = files.flatMap((file) => {
    const kind = !FORMATS.includes(file.name.split('.').at(-1)?.toLowerCase() ?? '')
      ? 'fileUnsupported'
      : file.size === 0
        ? 'fileEmpty'
        : file.size > 4 * MIB
          ? 'fileTooLarge'
          : null;
    return kind ? [t(`registration.${kind}`, { name: file.name })] : [];
  });
  if (existing.length + files.length > 5) invalid.push(t('registration.tooManyFiles'));
  if ([...existing, ...files].reduce((sum, file) => sum + file.size, 0) > 8 * MIB)
    invalid.push(t('registration.filesTooLarge'));
  return (
    <Dialog
      open
      title={t('registration.filesTitle')}
      onClose={onClose}
      className="registration-files-dialog"
    >
      <form
        className="registration-file-form"
        onSubmit={(event) => {
          event.preventDefault();
          if (files.length && !invalid.length && !busy) onPrepare(files);
        }}
      >
        <p className="field-hint">{t('registration.filesIntro')}</p>
        <div
          className="registration-drop"
          data-dragging={dragging || undefined}
          onDragOver={(event) => {
            if (!event.dataTransfer.types.includes('Files')) return;
            event.preventDefault();
            if (!busy) setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={(event) => {
            event.preventDefault();
            setDragging(false);
            if (!busy) add(Array.from(event.dataTransfer.files));
          }}
        >
          <UploadCloud size={30} aria-hidden="true" />
          <strong>{t('registration.drop')}</strong>
          <Button variant="secondary" disabled={busy} onClick={() => input.current?.click()}>
            {t('registration.chooseFile')}
          </Button>
          <input
            ref={input}
            type="file"
            hidden
            multiple
            accept={FORMATS.map((format) => `.${format}`).join(',')}
            aria-label={t('registration.chooseFile')}
            disabled={busy}
            onChange={(event) => {
              add(Array.from(event.target.files ?? []));
              event.target.value = '';
            }}
          />
        </div>
        <p className="registration-file-formats">{t('registration.formats')}</p>
        {!!existing.length && (
          <div>
            <h3>{t('registration.attachedFiles')}</h3>
            <ul className="registration-file-list">
              {existing.map((file) => (
                <li key={file.id}>
                  <FileText size={16} aria-hidden="true" />
                  <span title={file.name}>{file.name}</span>
                  {file.ready && <Check size={15} aria-hidden="true" />}
                </li>
              ))}
            </ul>
          </div>
        )}
        {!!files.length && (
          <div>
            <h3>{t('registration.chosenFiles')}</h3>
            <ul className="registration-file-list">
              {files.map((file) => (
                <li key={fileKey(file)}>
                  <FileText size={16} aria-hidden="true" />
                  <span title={file.name}>{file.name}</span>
                  <small>
                    {(file.size / 1024).toLocaleString(locale(), { maximumFractionDigits: 1 })} KiB
                  </small>
                  <button
                    type="button"
                    aria-label={t('registration.removeFile', { name: file.name })}
                    disabled={busy}
                    onClick={() => setFiles((current) => current.filter((f) => f !== file))}
                  >
                    <X size={15} aria-hidden="true" />
                  </button>
                </li>
              ))}
            </ul>
          </div>
        )}
        {!!invalid.length && (
          <ul className="registration-file-errors" role="alert">
            {invalid.map((error, index) => (
              <li key={index}>{error}</li>
            ))}
          </ul>
        )}
        <div className="registration-file-actions">
          <Button variant="secondary" onClick={onClose}>
            {t('cancel')}
          </Button>
          <Button type="submit" disabled={busy || !files.length || !!invalid.length}>
            {t('registration.prepareFiles')}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
