import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Database, FileText, FolderPlus, MessageSquareText, type LucideIcon } from 'lucide-react';
import { type FormEvent, useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import { KNOWLEDGE_LANGUAGES, type KnowledgeLanguage } from '../../lib/knowledge';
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

/** Keep the project's existing base first when it remains selected. */
function orderedLanguages(languages: KnowledgeLanguage[], base: KnowledgeLanguage) {
  return [base, ...KNOWLEDGE_LANGUAGES.filter((language) => language !== base)].filter((language) =>
    languages.includes(language),
  );
}

export function LanguageFields({
  languages,
  onLanguages,
  base = 'ko',
  note,
}: {
  languages: KnowledgeLanguage[];
  onLanguages: (languages: KnowledgeLanguage[]) => void;
  base?: KnowledgeLanguage;
  note?: string;
}) {
  const { t } = useTranslation('projects');
  const hint = useId();
  const all = KNOWLEDGE_LANGUAGES.every((language) => languages.includes(language));
  const labels = {
    ko: 'create.languageKo',
    en: 'create.languageEn',
    ja: 'create.languageJa',
  } as const;
  return (
    <fieldset className="project-language-fields" aria-describedby={hint}>
      <legend className="create-project-label">{t('create.languages')}</legend>
      <label className="project-language-all">
        <input
          type="checkbox"
          checked={all}
          ref={(element) => {
            if (element) element.indeterminate = !all && languages.length > 0;
          }}
          onChange={(event) =>
            onLanguages(
              event.target.checked ? orderedLanguages([...KNOWLEDGE_LANGUAGES], base) : [],
            )
          }
        />
        {t('create.languageAll')}
      </label>
      <div className="project-language-options">
        {KNOWLEDGE_LANGUAGES.map((language) => (
          <label key={language}>
            <input
              type="checkbox"
              checked={languages.includes(language)}
              onChange={(event) =>
                onLanguages(
                  orderedLanguages(
                    event.target.checked
                      ? [...languages, language]
                      : languages.filter((value) => value !== language),
                    base,
                  ),
                )
              }
            />
            {t(labels[language])}
          </label>
        ))}
      </div>
      <span id={hint} className="field-hint">
        {!languages.length ? t('create.languageRequired') : (note ?? t('create.languagesHint'))}
      </span>
    </fieldset>
  );
}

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
  const [languages, setLanguages] = useState<KnowledgeLanguage[]>([...KNOWLEDGE_LANGUAGES]);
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
    setLanguages([...KNOWLEDGE_LANGUAGES]);
    create.reset();
    onClose();
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    if (!languages.length) return;
    create.mutate({
      name: name.trim(),
      description: description.trim(),
      knowledge_languages: languages,
    });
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
        <LanguageFields languages={languages} onLanguages={setLanguages} />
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
          <Button type="submit" disabled={!name.trim() || !languages.length || create.isPending}>
            {create.isPending ? t('create.creating') : t('create.submit')}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
