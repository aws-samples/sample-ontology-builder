import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Database, FileText, FolderPlus, MessageSquareText, type LucideIcon } from 'lucide-react';
import { useState, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import { projectsApi } from '../../lib/projects';
import { keys } from '../../lib/query-keys';

const NAME_MAX = 80;
const DESCRIPTION_MAX = 500;

// What comes after: the project is where data, documents and questions meet.
const NEXT: { key: 'connect' | 'documents' | 'ask'; icon: LucideIcon }[] = [
  { key: 'connect', icon: Database },
  { key: 'documents', icon: FileText },
  { key: 'ask', icon: MessageSquareText },
];

/** A project's name and description, as it is made and as it is edited. */
export function ProjectFields({
  name,
  description,
  onName,
  onDescription,
}: {
  name: string;
  description: string;
  onName: (name: string) => void;
  onDescription: (description: string) => void;
}) {
  const { t } = useTranslation('projects');
  return (
    <>
      <label className="field">
        <span className="create-project-label">
          {t('create.name')}
          <small>
            {name.length}/{NAME_MAX}
          </small>
        </span>
        <input
          required
          autoFocus
          maxLength={NAME_MAX}
          placeholder={t('create.namePlaceholder')}
          value={name}
          onChange={(event) => onName(event.target.value)}
        />
        <span className="field-hint">{t('create.nameHint')}</span>
      </label>
      <label className="field">
        <span className="create-project-label">
          {t('create.description')}
          <small>
            {description.length}/{DESCRIPTION_MAX}
          </small>
        </span>
        <textarea
          maxLength={DESCRIPTION_MAX}
          placeholder={t('create.descriptionPlaceholder')}
          value={description}
          onChange={(event) => onDescription(event.target.value)}
        />
        <span className="field-hint">{t('create.descriptionHint')}</span>
      </label>
    </>
  );
}

/** A new project, and what it is for; once made, it opens. */
export function CreateProjectDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { t } = useTranslation('projects');
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const create = useMutation({
    mutationFn: projectsApi.create,
    onSuccess: async (project) => {
      await queryClient.invalidateQueries({ queryKey: keys.projects });
      close();
      void navigate(`/projects/${encodeURIComponent(project.id)}`);
    },
  });

  function close() {
    setName('');
    setDescription('');
    create.reset();
    onClose();
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    create.mutate({ name: name.trim(), description: description.trim() });
  }

  return (
    <Dialog open={open} title={t('new')} onClose={close}>
      <form className="create-project-form" onSubmit={submit}>
        <p className="create-project-intro">
          <span className="create-project-mark" aria-hidden="true">
            <FolderPlus size={18} />
          </span>
          {t('create.intro')}
        </p>
        <ProjectFields
          name={name}
          description={description}
          onName={setName}
          onDescription={setDescription}
        />
        <section className="create-project-next" aria-label={t('create.nextTitle')}>
          <h3>{t('create.nextTitle')}</h3>
          <ol>
            {NEXT.map(({ key, icon: Icon }) => (
              <li key={key}>
                <Icon size={16} aria-hidden="true" />
                <span>
                  <strong>{t(`create.next.${key}.title`)}</strong>
                  <small>{t(`create.next.${key}.caption`)}</small>
                </span>
              </li>
            ))}
          </ol>
        </section>
        {create.isError && (
          <p className="create-project-error" role="alert">
            {create.error.message}
          </p>
        )}
        <div className="create-project-actions">
          <Button variant="ghost" onClick={close}>
            {t('create.cancel')}
          </Button>
          <Button type="submit" disabled={!name.trim() || create.isPending}>
            {create.isPending ? t('create.creating') : t('create.submit')}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
