import { useQueryClient } from '@tanstack/react-query';
import { FileText, FolderOpen, Globe } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import { collectionKeys, type DocumentCollection } from '../../lib/document-collections';
import type { LibraryEntry } from '../../lib/document-library';
import { CollectionContents, CollectionUpload, type CollectionTab } from './DocumentCollections';
import { DocumentUploadDialog } from './DocumentUploadDialog';
import { WebSourceSteps } from './WebSources';

export function AddDocumentDialog({
  projectId,
  onClose,
}: {
  projectId: string;
  onClose: () => void;
}) {
  const { t } = useTranslation('documents');
  const [kind, setKind] = useState<'file' | 'folder' | 'web'>();
  const [webId, setWebId] = useState<string>();
  const [prepared, setPrepared] = useState<{ id: string; name: string }>();
  const cache = useQueryClient();
  return (
    <>
      {!kind && !prepared && (
        <Dialog open title={t('list.add')} onClose={onClose} className="document-add-dialog">
          <div className="document-add-body">
            <p>{t('library.choose')}</p>
            <div className="document-add-methods">
              {(
                [
                  { kind: 'file', Icon: FileText },
                  { kind: 'folder', Icon: FolderOpen },
                  { kind: 'web', Icon: Globe },
                ] as const
              ).map(({ kind: value, Icon }) => (
                <button key={value} type="button" onClick={() => setKind(value)}>
                  <Icon size={24} aria-hidden="true" />
                  <strong>{t(`library.${value}`)}</strong>
                  <span>{t(`library.${value}Hint`)}</span>
                </button>
              ))}
            </div>
          </div>
        </Dialog>
      )}
      {kind === 'file' && <DocumentUploadDialog projectId={projectId} open onClose={onClose} />}
      {kind === 'folder' && (
        <CollectionUpload
          projectId={projectId}
          open
          onClose={onClose}
          onPrepared={(item, name) => {
            void cache.invalidateQueries({ queryKey: collectionKeys.all(projectId) });
            setKind(undefined);
            setPrepared({ id: item.id, name });
          }}
        />
      )}
      {kind === 'web' && (
        <Dialog open title={t('web.title')} onClose={onClose} className="web-source-dialog">
          <WebSourceSteps projectId={projectId} sourceId={webId} canEdit onCreated={setWebId} />
        </Dialog>
      )}
      {prepared && (
        <Dialog open title={prepared.name} onClose={onClose} className="collection-dialog">
          <CollectionContents
            projectId={projectId}
            importId={prepared.id}
            canEdit
            onImport={(id) => setPrepared({ ...prepared, id })}
          />
        </Dialog>
      )}
    </>
  );
}

export function LibraryDocumentDialog({
  projectId,
  entry,
  canEdit,
  onClose,
  initialTab = 'documents',
}: {
  projectId: string;
  entry: Exclude<LibraryEntry, { kind: 'file' }>;
  canEdit: boolean;
  onClose: () => void;
  initialTab?: CollectionTab;
}) {
  const { t } = useTranslation('documents');
  const collection = entry.collection;
  const currentImport = collection
    ? collection.import.phase === 'cancelled' && collection.active_import
      ? collection.active_import
      : collection.pending_import || collection.active_import
    : entry.kind === 'web'
      ? entry.web.import_id
      : '';
  const [selectedImport, setImportId] = useState<string>();
  const importId = selectedImport ?? currentImport;
  const [settings, setSettings] = useState(false);
  const [contentsTab, setContentsTab] = useState<CollectionTab>(initialTab);
  const [upload, setUpload] = useState<DocumentCollection>();
  const cache = useQueryClient();
  return (
    <>
      <Dialog
        open
        title={entry.name}
        onClose={onClose}
        className="collection-dialog library-document-dialog"
      >
        <div className="library-document-toolbar">
          <span>{t(`library.${entry.kind}`)}</span>
          {entry.kind === 'web' && (
            <span className="library-url" title={entry.web.start_url}>
              {entry.web.start_url}
            </span>
          )}
          {entry.kind === 'web' && importId && (
            <Button
              variant="secondary"
              onClick={() => {
                if (settings) setContentsTab('documents');
                setSettings(!settings);
              }}
            >
              {t(settings ? 'library.contents' : 'library.webSettings')}
            </Button>
          )}
          {entry.kind === 'folder' &&
            canEdit &&
            collection &&
            !['uploaded', 'preparing', 'ready', 'analyzing'].includes(collection.import.phase) && (
              <Button variant="secondary" onClick={() => setUpload(collection)}>
                {t('collection.update')}
              </Button>
            )}
        </div>
        {entry.kind === 'web' && (settings || !importId) ? (
          <div className="library-settings-scroll">
            <WebSourceSteps
              projectId={projectId}
              sourceId={entry.id}
              canEdit={canEdit}
              onCreated={() => {}}
              onReview={() => {
                setContentsTab('proposals');
                setSettings(false);
              }}
            />
          </div>
        ) : (
          <CollectionContents
            key={`${importId}-${contentsTab}`}
            projectId={projectId}
            importId={importId}
            canEdit={canEdit}
            onImport={setImportId}
            initialTab={contentsTab}
          />
        )}
      </Dialog>
      {upload && (
        <CollectionUpload
          projectId={projectId}
          open
          target={upload}
          onClose={() => setUpload(undefined)}
          onPrepared={(item) => {
            setUpload(undefined);
            setImportId(item.id);
            void cache.invalidateQueries({ queryKey: collectionKeys.all(projectId) });
          }}
        />
      )}
    </>
  );
}
