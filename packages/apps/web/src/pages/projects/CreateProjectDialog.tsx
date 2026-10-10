import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Database, FileText, FolderPlus, MessageSquareText, type LucideIcon } from 'lucide-react';
import { useState, type FormEvent } from 'react';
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

/** The choices of a project's knowledge languages: every language, or one alone. */
export type LanguageChoice = 'all' | KnowledgeLanguage;
const CHOICES: { value: LanguageChoice; key: string }[] = [
  { value: 'all', key: 'create.languageAll' },
  { value: 'ko', key: 'create.languageKo' },
  { value: 'en', key: 'create.languageEn' },
  { value: 'ja', key: 'create.languageJa' },
];

/** The choice a project's languages are; none when they are some other set. */
export function choiceOf(languages: string[]): LanguageChoice | null {
  if (languages.length === KNOWLEDGE_LANGUAGES.length) return 'all';
  return languages.length === 1 ? (languages[0] as KnowledgeLanguage) : null;
}

/**
 * The languages a choice makes, its base first: every language keeps `base` first (the
 * one the analysis writes in, Korean for a new project); one alone is that one.
 */
export function languagesOf(choice: LanguageChoice, base: string = 'ko'): KnowledgeLanguage[] {
  if (choice !== 'all') return [choice];
  const first = KNOWLEDGE_LANGUAGES.find((l) => l === base) ?? 'ko';
  return [first, ...KNOWLEDGE_LANGUAGES.filter((l) => l !== first)];
}

/** The project's knowledge languages: the analysis writes in the first, the rest are translations. */
export function LanguageFields({
  choice,
  onChoice,
  note,
}: {
  choice: LanguageChoice | null;
  onChoice: (choice: LanguageChoice) => void;
  note?: string;
}) {
  const { t } = useTranslation('projects');
  return (
    <fieldset className="field language-choice">
      <legend className="create-project-label">{t('create.languages')}</legend>
      <div className="language-choice-options" role="radiogroup">
        {CHOICES.map(({ value, key }) => (
          <label key={value} className="language-choice-option">
            <input
              type="radio"
              name="knowledge-languages"
              value={value}
              checked={choice === value}
              onChange={() => onChoice(value)}
            />
            <span>{t(key as 'create.languageAll')}</span>
          </label>
        ))}
      </div>
      <span className="field-hint">{note ?? t('create.languagesHint')}</span>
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
  const [choice, setChoice] = useState<LanguageChoice>('all');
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
    setChoice('all');
    create.reset();
    onClose();
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    create.mutate({
      name: name.trim(),
      description: description.trim(),
      knowledge_languages: languagesOf(choice),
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
        <LanguageFields choice={choice} onChoice={setChoice} />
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
