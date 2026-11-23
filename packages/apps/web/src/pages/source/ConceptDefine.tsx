import { useMutation } from '@tanstack/react-query';
import { ArrowLeft, Sparkles, Wand2 } from 'lucide-react';
import { AnimatePresence, motion } from 'motion/react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import { fade, spring } from '../../components/motion';
import { jobError } from '../../lib/jobs';
import { knowledgeApi, type DefinitionDraft, type KnowledgeSnapshot } from '../../lib/knowledge';
import { useDraft } from './DraftContext';
import { DefinitionTree } from './DefinitionTree';
import { definitionAdd } from './knowledge-edits';

/**
 * A concept defined in one sentence: written as a person says it, drafted by the model
 * onto the catalog (one call), shown back as a picture of what it is a kind of and its
 * conditions, and, the name checked, added to the draft as every edit is (reviewed with
 * its impact before it applies). Nothing is kept until then.
 */
export function ConceptDefineButton({
  snapshot,
  taken,
  again,
}: {
  snapshot: KnowledgeSnapshot;
  /** The words the knowledge holds already (a definition of one replaces it). */
  taken: string[];
  /** A concept defined before, defined again: its sentence and name to start from. */
  again?: { name: string; meaning: string };
}) {
  const { t } = useTranslation('knowledge');
  const draft = useDraft();
  const [open, setOpen] = useState(false);
  const [text, setText] = useState(again?.meaning ?? '');
  const [name, setName] = useState(again?.name ?? '');
  const [synonyms, setSynonyms] = useState('');
  const read = useMutation({
    mutationFn: () =>
      knowledgeApi.draftDefinition(draft!.projectId!, {
        text: text.trim(),
        ...(again ? { name: again.name } : {}),
      }),
    onSuccess: (found: DefinitionDraft) => setName(again?.name ?? found.name),
  });
  if (!draft?.projectId) return null;
  const close = () => {
    setOpen(false);
    setText(again?.meaning ?? '');
    setName(again?.name ?? '');
    setSynonyms('');
    read.reset();
  };
  const found = read.data;
  const replaces = taken.some((w) => w.toLowerCase() === name.trim().toLowerCase());
  return (
    <>
      <button
        type="button"
        className="edit-button define-button"
        aria-label={again ? t('define.againLabel', { name: again.name }) : undefined}
        onClick={() => setOpen(true)}
      >
        <Sparkles size={13} aria-hidden="true" />
        {again ? t('define.again') : t('define.button')}
      </button>
      <Dialog open={open} title={t('define.title')} onClose={close} className="define-dialog">
        <AnimatePresence mode="wait" initial={false}>
          {!found ? (
            <motion.form
              key="write"
              className="define-write"
              initial={{ opacity: 0, y: 8 }}
              animate={{ opacity: 1, y: 0, transition: spring.gentle }}
              exit={{ opacity: 0, y: -8, transition: fade(0.16) }}
              onSubmit={(event) => {
                event.preventDefault();
                if (text.trim().length > 1 && !read.isPending) read.mutate();
              }}
            >
              <p className="define-lead">{t('define.lead')}</p>
              <textarea
                className="define-sentence"
                value={text}
                autoFocus
                rows={3}
                maxLength={1000}
                aria-label={t('define.sentence')}
                placeholder={t('define.placeholder')}
                disabled={read.isPending}
                onChange={(event) => setText(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) {
                    event.preventDefault();
                    event.currentTarget.form?.requestSubmit();
                  }
                }}
              />
              {read.isPending && (
                <div className="define-reading" role="status">
                  <span className="define-dots" aria-hidden="true">
                    <i />
                    <i />
                    <i />
                  </span>
                  {t('define.reading')}
                </div>
              )}
              {read.isError && (
                <p className="field-error" role="alert">
                  {jobError(read.error instanceof Error ? read.error.message : String(read.error))}
                </p>
              )}
              <div className="edit-actions">
                <Button variant="secondary" type="button" onClick={close}>
                  {t('editor.cancel')}
                </Button>
                <Button type="submit" disabled={text.trim().length < 2 || read.isPending}>
                  <Wand2 size={14} aria-hidden="true" />
                  {t('define.read')}
                </Button>
              </div>
            </motion.form>
          ) : (
            <motion.form
              key="review"
              className="define-review"
              initial={{ opacity: 0, y: 8 }}
              animate={{ opacity: 1, y: 0, transition: spring.gentle }}
              exit={{ opacity: 0, transition: fade(0.12) }}
              onSubmit={(event) => {
                event.preventDefault();
                if (!name.trim()) return;
                draft.add(definitionAdd(found, { name, synonyms }, new Date()));
                close();
              }}
            >
              <label className="define-name">
                <span>{t('define.name')}</span>
                <input
                  value={name}
                  autoFocus={!found.name}
                  maxLength={120}
                  placeholder={t('define.namePlaceholder')}
                  onChange={(event) => setName(event.target.value)}
                />
              </label>
              {replaces && <p className="field-hint">{t('editor.termReplaces')}</p>}
              <DefinitionTree
                name={name.trim()}
                structure={found.structure}
                parent={found.parent}
                snapshot={snapshot}
              />
              <p className="define-legend">
                <span data-state="applied">{t('define.state.applied')}</span>
                <span data-state="later">{t('define.state.later')}</span>
                <span data-state="unknown">{t('define.state.unknown')}</span>
              </p>
              <p className="define-meaning">“{found.meaning}”</p>
              <label className="define-synonyms">
                <span>{t('editor.otherWords')}</span>
                <input
                  value={synonyms}
                  placeholder={t('define.synonymsPlaceholder')}
                  onChange={(event) => setSynonyms(event.target.value)}
                />
              </label>
              <div className="edit-actions">
                <Button variant="secondary" type="button" onClick={() => read.reset()}>
                  <ArrowLeft size={14} aria-hidden="true" />
                  {t('define.rewrite')}
                </Button>
                <Button type="submit" disabled={!name.trim()}>
                  {t('editor.addToDraft')}
                </Button>
              </div>
            </motion.form>
          )}
        </AnimatePresence>
      </Dialog>
    </>
  );
}
