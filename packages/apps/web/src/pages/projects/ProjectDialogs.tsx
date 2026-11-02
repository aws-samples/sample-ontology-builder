import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Trash2 } from 'lucide-react';
import { useState, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import type { KnowledgeLanguage } from '../../lib/knowledge';
import { projectsApi, type Project } from '../../lib/projects';
import { LanguageFields, ProjectFields } from './CreateProjectDialog';
import { keys } from '../../lib/query-keys';
import './projects.css';

/** A project's name and description, changed. */
export function EditProjectDialog({
  project,
  onClose,
  title,
}: {
  project: Project;
  onClose: () => void;
  title?: string;
}) {
  const { t } = useTranslation('projects');
  const { t: tk } = useTranslation('knowledge');
  const queryClient = useQueryClient();
  const [name, setName] = useState(project.name);
  const [description, setDescription] = useState(project.description);
  const languages = (project.knowledge_languages ?? ['ko']) as KnowledgeLanguage[];
  const [chosen, setChosen] = useState<KnowledgeLanguage[]>(languages);
  const base = languages[0] ?? 'ko';
  const save = useMutation({
    mutationFn: () =>
      projectsApi.rename(project.id, {
        name: name.trim(),
        description: description.trim(),
        // Sent when changed: left out, they stay as they are.
        ...(chosen.join() !== languages.join() && {
          knowledge_languages: chosen as KnowledgeLanguage[],
        }),
      }),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: keys.projects });
      await queryClient.invalidateQueries({ queryKey: keys.projectDetail(project.id) });
      onClose();
    },
  });
  const unchanged =
    name.trim() === project.name &&
    description.trim() === project.description &&
    chosen.join() === languages.join();
  return (
    <Dialog open title={title ?? t('edit.title')} onClose={onClose}>
      <form
        className="create-project-form"
        onSubmit={(event: FormEvent) => {
          event.preventDefault();
          save.mutate();
        }}
      >
        <ProjectFields
          name={name}
          description={description}
          onName={setName}
          onDescription={setDescription}
        />
        <LanguageFields
          languages={chosen}
          onLanguages={setChosen}
          base={base}
          note={t('create.baseLocked', {
            language: tk(`languages.${base as KnowledgeLanguage}`),
          })}
        />
        {save.isError && (
          <p className="create-project-error" role="alert">
            {save.error.message}
          </p>
        )}
        <div className="create-project-actions">
          <Button variant="ghost" onClick={onClose}>
            {t('create.cancel')}
          </Button>
          <Button
            type="submit"
            disabled={!name.trim() || !chosen.length || unchanged || save.isPending}
          >
            {save.isPending ? t('edit.saving') : t('edit.submit')}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

/**
 * Deleting a project, which cannot be undone: what goes with it is said, and its name is
 * typed again before the button works.
 */
export function DeleteProjectDialog({
  project,
  onClose,
}: {
  project: Project;
  onClose: () => void;
}) {
  const { t } = useTranslation('projects');
  const queryClient = useQueryClient();
  const [typed, setTyped] = useState('');
  const remove = useMutation({
    mutationFn: () => projectsApi.remove(project.id, typed.trim()),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: keys.projects });
      onClose();
    },
  });
  return (
    <Dialog open title={t('remove.title')} onClose={onClose}>
      <form
        className="create-project-form"
        onSubmit={(event: FormEvent) => {
          event.preventDefault();
          if (typed.trim() === project.name) remove.mutate();
        }}
      >
        <p className="delete-project-warning">
          <Trash2 size={16} aria-hidden="true" />
          {t('remove.warning', { name: project.name })}
        </p>
        <ul className="delete-project-what">
          <li>{t('remove.what.knowledge')}</li>
          <li>{t('remove.what.sources')}</li>
          <li>{t('remove.what.questions')}</li>
        </ul>
        <p className="field-hint">{t('remove.kept')}</p>
        <label className="field">
          <span className="create-project-label">{t('remove.type', { name: project.name })}</span>
          <input
            autoFocus
            value={typed}
            placeholder={project.name}
            onChange={(event) => setTyped(event.target.value)}
          />
        </label>
        {remove.isError && (
          <p className="create-project-error" role="alert">
            {remove.error.message}
          </p>
        )}
        <div className="create-project-actions">
          <Button variant="ghost" onClick={onClose}>
            {t('create.cancel')}
          </Button>
          <Button
            type="submit"
            variant="danger"
            disabled={typed.trim() !== project.name || remove.isPending}
          >
            {remove.isPending ? t('remove.deleting') : t('remove.submit')}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
