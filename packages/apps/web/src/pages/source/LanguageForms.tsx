import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Languages, RefreshCw } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import {
  knowledgeApi,
  type Change,
  type FormTarget,
  type KnowledgeLanguage,
  type TextForm,
  type Worded,
} from '../../lib/knowledge';
import { keys } from '../../lib/query-keys';
import { useDraft } from './DraftContext';
import { Field } from './edit-parts';
import { words } from './knowledge-edits';
import { LoadError } from '../../components/LoadError';

// An item's words in the knowledge's other languages (knowledge/forms.py): what each holds
// (translated, written by a person, to check again, none yet), edited beside the base words
// in the item's own edit dialog, and sent as `form.set` changes in the same draft.

/** The project's knowledge languages and what each holds, read once a version. */
export function useKnowledgeLanguages(projectId: string | undefined, watchAfter?: string | null) {
  return useQuery({
    queryKey: keys.knowledge.translations(projectId ?? ''),
    queryFn: () => knowledgeApi.translations(projectId!),
    enabled: Boolean(projectId),
    retry: false,
    staleTime: 60_000,
    refetchInterval: (query) => {
      if (watchAfter === undefined) return false;
      const data = query.state.data;
      const finished = data?.last && data.last.at !== watchAfter && !data.last.more;
      return finished ? false : 3000;
    },
  });
}

/** The languages an item's forms are written in (the project's, but the base one), and
 * the base one its own words are. */
function useOtherLanguages(): { base: string; others: KnowledgeLanguage[] } {
  const draft = useDraft();
  const languages = useKnowledgeLanguages(draft?.projectId);
  const data = languages.data;
  if (!data?.languages) return { base: '', others: [] };
  const others = data.languages.filter((l) => l !== data.base_language) as KnowledgeLanguage[];
  return { base: data.base_language, others };
}

type Fields = 'label' | 'description' | 'synonyms';
type Typed = { label: string; description: string; synonyms: string };

const typedOf = (form: TextForm | undefined): Typed => ({
  label: form?.label ?? '',
  description: form?.description ?? '',
  synonyms: (form?.synonyms ?? []).join(', '),
});

/** What a person typed for an item's other languages, and the changes it makes. */
export function useLanguageForms(item: Worded, target: FormTarget, id: string, fields: Fields[]) {
  const { base, others: languages } = useOtherLanguages();
  const [typed, setTyped] = useState<Record<string, Typed>>({});
  const value = (lang: string) => typed[lang] ?? typedOf(item.i18n?.[lang]);
  const set = (lang: string, field: keyof Typed, text: string) =>
    setTyped((now) => ({ ...now, [lang]: { ...value(lang), [field]: text } }));
  /** A form whose base words changed, kept as it is: written again for the words now. */
  const [kept, setKept] = useState<Set<string>>(new Set());
  const changes = (): Change[] =>
    languages.flatMap((lang): Change[] => {
      const now = value(lang);
      const was = typedOf(item.i18n?.[lang]);
      const edited = fields.some((f) => now[f] !== was[f]);
      if (!edited && !kept.has(lang)) return [];
      return [
        {
          kind: 'form.set',
          target,
          id,
          lang,
          ...(fields.includes('label') && { label: now.label.trim() }),
          ...(fields.includes('description') && { description: now.description.trim() }),
          ...(fields.includes('synonyms') && { synonyms: words(now.synonyms) }),
        },
      ];
    });
  return {
    base,
    languages,
    value,
    set,
    changes,
    kept,
    keep: (lang: string) => setKept((now) => new Set([...now, lang])),
  };
}

/** The item's words in each other language, under its base words in the edit dialog. */
export function LanguageForms({
  item,
  forms,
  fields,
  meaning = false,
}: {
  item: Worded;
  forms: ReturnType<typeof useLanguageForms>;
  fields: Fields[];
  /** A term: its description is its meaning. */
  meaning?: boolean;
}) {
  const { t } = useTranslation('knowledge');
  if (!forms.languages.length) return null;
  return (
    <section className="language-forms" aria-label={t('forms.title')}>
      <h4>
        <Languages size={13} aria-hidden="true" />
        {t('forms.title')}
      </h4>
      <p className="edit-note">
        {t('forms.base', { language: t(`languages.${forms.base as KnowledgeLanguage}`) })}{' '}
        {t('forms.hint')}
      </p>
      {forms.languages.map((lang) => {
        const held = item.i18n?.[lang];
        const now = forms.value(lang);
        const status = !held
          ? 'missing'
          : held.needs_review && !forms.kept.has(lang)
            ? 'review'
            : held.origin;
        return (
          <div key={lang} className="language-form" lang={lang}>
            <div className="language-form-head">
              <strong>{t(`languages.${lang}`)}</strong>
              <span className={`form-status ${status}`}>{t(`forms.${status}`)}</span>
              {status === 'review' && (
                <button type="button" className="edit-button" onClick={() => forms.keep(lang)}>
                  {t('forms.keep')}
                </button>
              )}
            </div>
            {fields.includes('label') && (
              <Field label={t('forms.label')}>
                <input
                  value={now.label}
                  onChange={(e) => forms.set(lang, 'label', e.target.value)}
                />
              </Field>
            )}
            {fields.includes('description') && (
              <Field label={t(meaning ? 'forms.meaning' : 'forms.description')}>
                <textarea
                  rows={2}
                  value={now.description}
                  onChange={(e) => forms.set(lang, 'description', e.target.value)}
                />
              </Field>
            )}
            {fields.includes('synonyms') && (
              <Field label={t('forms.synonyms')}>
                <input
                  value={now.synonyms}
                  onChange={(e) => forms.set(lang, 'synonyms', e.target.value)}
                />
              </Field>
            )}
          </div>
        );
      })}
    </section>
  );
}

/**
 * What the knowledge's other languages hold (missing, to check again) and, for an editor,
 * a retry of what is missing: one line beside the knowledge's tools.
 */
export function TranslationStatus({ projectId, canEdit }: { projectId: string; canEdit: boolean }) {
  const { t } = useTranslation('knowledge');
  const client = useQueryClient();
  const retry = useMutation<null, Error, string | null>({
    mutationFn: () => knowledgeApi.translate(projectId),
    onSuccess: () => client.invalidateQueries({ queryKey: keys.knowledge.all(projectId) }),
  });
  const found = useKnowledgeLanguages(projectId, retry.isSuccess ? retry.variables : undefined);
  const data = found.data;
  // An answer of another shape (an older API) says nothing about languages.
  if (!data?.languages || data.languages.length < 2 || !data.counts) return null;
  const others = Object.entries(data.counts);
  const missing = others.reduce((n, [, c]) => n + c.missing, 0);
  const waiting =
    retry.isPending ||
    (retry.isSuccess && (!data.last || data.last.at === retry.variables || data.last.more));
  return (
    <div className="translation-status" role="status">
      <Languages size={13} aria-hidden="true" />
      <span className="visually-hidden">{t('forms.status')}</span>
      {others.map(([lang, c]) => {
        const language = t(`languages.${lang as KnowledgeLanguage}`);
        return (
          <span key={lang} className={c.missing ? 'missing' : c.review ? 'review' : 'complete'}>
            {c.missing
              ? t('forms.missingCount', { language, count: c.missing })
              : c.review
                ? t('forms.reviewCount', { language, count: c.review })
                : t('forms.complete', { language })}
          </span>
        );
      })}
      {data.last?.failed ? (
        <span className="missing">{t('forms.lastFailed', { count: data.last.failed })}</span>
      ) : null}
      {canEdit && missing > 0 && (
        <button
          type="button"
          className="edit-button"
          disabled={waiting}
          onClick={() => retry.mutate(data.last?.at ?? null)}
        >
          <RefreshCw size={12} aria-hidden="true" />
          {waiting ? t('forms.started') : t('forms.retry')}
        </button>
      )}
      {retry.isSuccess && !waiting && missing > 0 && (
        <span className="missing">{t('forms.incomplete', { count: missing })}</span>
      )}
      {retry.isError && <LoadError error={retry.error} compact />}
      {found.isError && (
        <LoadError error={found.error} onRetry={() => void found.refetch()} compact />
      )}
    </div>
  );
}
