import { useMutation, useQuery } from '@tanstack/react-query';
import { ArrowLeft, Check, Plus, Sparkles, Wand2, X } from 'lucide-react';
import { AnimatePresence, motion } from 'motion/react';
import { useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import { fade, spring } from '../../components/motion';
import { jobError } from '../../lib/jobs';
import {
  knowledgeApi,
  type DefinitionDraft,
  type DraftWord,
  type ItemRef,
  type KnowledgeSnapshot,
  type TermKnowledge,
} from '../../lib/knowledge';
import { useDraft } from './DraftContext';
import { DefinitionInferences, inferenceKey } from './DefinitionInferences';
import { DefinitionTree } from './DefinitionTree';
import {
  DefinitionWords,
  firstChoices,
  namedWords,
  newItems,
  termsWithChoices,
  withChoices,
  relationUseKey,
  type RelationUse,
  type UseBounds,
  type UseValues,
  type WordChoices,
} from './DefinitionWords';
import { draftedTerm } from './knowledge-draft';
import { definitionAdd, kindOfChange, words as wordsOf } from './knowledge-edits';

/** A concept defined within another's window: the term it will be, and the concepts its own
 * sentence named that nothing says yet (to define next, as the first one's). */
type Made = { term: TermKnowledge; undefined: string[]; vocabulary: DraftWord[] };

/** The defined concepts a structure's relations relate it to (each a relation's target). */
const relatedTerms = (structure: TermKnowledge['structure']) =>
  (structure?.relations ?? []).flatMap((r) => (r.target_kind === 'term' ? [r.target] : []));

/** `term` referring to those of `made` its sentence named (`wanted`): each it is made of in
 * its `uses`, its words no longer left unsaid. One a relation of it relates it to is that
 * relation's target alone, never a plain use besides it ("소비상권 근처" is near one, not
 * one itself), as when the word names one defined before (concept_definitions._with_words). */
function withMade(term: TermKnowledge, wanted: string[], made: Made[]): TermKnowledge {
  const structure = term.structure;
  if (!structure) return term;
  const mine = made
    .map((m) => m.term.term)
    .filter((n) => wanted.some((w) => w.toLowerCase() === n.toLowerCase()));
  if (!mine.length) return term;
  const related = new Set(relatedTerms(structure).map((x) => x.toLowerCase()));
  return {
    ...term,
    structure: {
      ...structure,
      uses: [
        ...new Set([
          ...(structure.uses ?? []),
          ...mine.filter((n) => !related.has(n.toLowerCase())),
        ]),
      ],
      // A part holding its name ("소비상권이 아닌") is no part it says: only the name itself.
      unmapped: structure.unmapped.filter(
        (u) => !mine.some((n) => u.trim().toLowerCase() === n.toLowerCase()),
      ),
    },
  };
}

/** `terms` with each after those of them it is made of (`uses`) or related to (a relation's
 * target), deepest first: each is there when the next is applied. */
function madeFirst(terms: TermKnowledge[]): TermKnowledge[] {
  const by = new Map(terms.map((x) => [x.term, x]));
  const out: TermKnowledge[] = [];
  const visit = (term: TermKnowledge, path: string[]) => {
    if (out.includes(term) || path.includes(term.term)) return;
    for (const used of [...(term.structure?.uses ?? []), ...relatedTerms(term.structure)]) {
      const inner = by.get(used);
      if (inner) visit(inner, [...path, term.term]);
    }
    out.push(term);
  };
  for (const term of terms) visit(term, []);
  return out;
}

const asTerm = (found: DefinitionDraft, name: string, synonyms = ''): TermKnowledge => {
  const change = definitionAdd(found, { name, synonyms }, new Date());
  if (change.kind !== 'term.add') throw new Error('a definition is a term');
  return change.term;
};

/**
 * A concept defined in one sentence: written as a person says it, drafted by the model
 * onto the catalog (one call), shown back as a picture of what it is a kind of and its
 * conditions, and, the name checked, added to the draft as every edit is (reviewed with
 * its impact before it applies). Nothing is kept until then. A concept it is made of that
 * nothing says yet is defined in the same window, beneath the picture, and drawn into it at
 * once (never a window on a window: the picture stays in sight); those go into the draft
 * before it, so each is there when it is applied.
 */
export function ConceptDefineButton({
  snapshot,
  taken,
  again,
  prominent = false,
}: {
  snapshot: KnowledgeSnapshot;
  /** The words the knowledge holds already (a definition of one replaces it). */
  taken: string[];
  /** A concept defined before, defined again: its sentence and name to start from. */
  again?: { name: string; meaning: string };
  /** The way in where defining is what the place is for (the sources' definitions). */
  prominent?: boolean;
}) {
  const { t } = useTranslation('knowledge');
  const draft = useDraft();
  // Defined again: the term as it is now (its latest version in the draft, else the one
  // kept), its other words to start from and what the sentence does not say of it to keep.
  const before = again
    ? (draftedTerm(draft?.changes ?? [], again.name)?.term ??
      snapshot.terms?.find((x) => x.term.toLowerCase() === again.name.toLowerCase()))
    : undefined;
  const beforeWords = before?.synonyms.join(', ') ?? '';
  // Its sentence as it is now: the draft's when defined again there (review R05).
  const beforeMeaning = before?.meaning ?? again?.meaning ?? '';
  const [open, setOpen] = useState(false);
  const [text, setText] = useState(beforeMeaning);
  const [name, setName] = useState(again?.name ?? '');
  const [synonyms, setSynonyms] = useState(beforeWords);
  // The concepts it is made of, defined here (into the draft before it).
  const [made, setMade] = useState<Made[]>([]);
  // The one being defined beneath the picture.
  const [defining, setDefining] = useState<string | null>(null);
  // What the person said its named things and relations are (DefinitionWords).
  const [said, setSaid] = useState<WordChoices>({});
  // The value each use of a relation holds, by the use.
  const [values, setValues] = useState<UseValues>({});
  // How each use's value bounds it, by the use.
  const [bounds, setBounds] = useState<UseBounds>({});
  // The kinds the engine inferred that the person confirmed (DefinitionInferences).
  const [confirmedKeys, setConfirmed] = useState<Set<string>>(new Set());
  const read = useMutation({
    mutationFn: () =>
      knowledgeApi.draftDefinition(draft!.projectId!, {
        text: text.trim(),
        ...(again ? { name: again.name } : {}),
      }),
    onSuccess: (found: DefinitionDraft) => setName(again?.name ?? found.name),
  });
  const close = () => {
    setOpen(false);
    setText(beforeMeaning);
    setName(again?.name ?? '');
    setSynonyms(beforeWords);
    setMade([]);
    setDefining(null);
    setSaid({});
    setValues({});
    setBounds({});
    setConfirmed(new Set());
    read.reset();
  };
  const drafted = read.data;
  // What the draft holds already, not applied yet (defined here before, or in another window):
  // a word naming one is that one, linked, never defined or made again.
  const changes = draft?.changes ?? [];
  const pendingTerms = changes.flatMap((c) =>
    c.kind === 'term.add' && !made.some((m) => m.term.term === c.term.term) ? [c.term] : [],
  );
  const pendingKinds = changes.flatMap((c) => (c.kind === 'relation_type.add' ? [c.relation] : []));
  const pendingItems: ItemRef[] = changes.flatMap((c): ItemRef[] =>
    c.kind === 'individual.add'
      ? [{ kind: 'individual', id: c.individual.name, label: c.individual.name }]
      : c.kind === 'relation_type.add'
        ? [{ kind: 'relation', id: c.relation.name, label: c.relation.label }]
        : [],
  );
  const pendingAsMade: Made[] = pendingTerms.map((term) => ({
    term,
    undefined: [],
    vocabulary: [],
  }));
  const known = [...made, ...pendingAsMade];
  const named = (word: string) =>
    known.some((m) =>
      [m.term.term, ...m.term.synonyms].some((n) => n.toLowerCase() === word.toLowerCase()),
    );
  const pendingNamed = (word: string) =>
    pendingTerms.some((x) =>
      [x.term, ...x.synonyms].some((n) => n.toLowerCase() === word.toLowerCase()),
    );
  // Its named things and relations, and those of each defined here, as the person said.
  const words = namedWords([...(drafted?.vocabulary ?? []), ...made.flatMap((m) => m.vocabulary)]);
  const choices = firstChoices(words, said, pendingItems);
  // Each defined here refers to those defined here its own sentence named (two levels down).
  const linked = termsWithChoices(
    made.map((m) => withMade(m.term, m.undefined, known)),
    words,
    choices,
    values,
    bounds,
  );
  // Every use of a relation, each with its own value: this one's and each defined here.
  const uses: RelationUse[] = [
    ...(drafted?.structure.relations ?? []).map((relation) => ({ owner: '', relation })),
    ...made.flatMap((m) =>
      (m.term.structure?.relations ?? []).map((relation) => ({ owner: m.term.term, relation })),
    ),
  ].map((u) => ({ ...u, key: relationUseKey(u.owner, u.relation) }));
  // What it is, with the concepts defined here referred to (`uses`), their words no longer
  // left unsaid.
  const shaped: DefinitionDraft | undefined = drafted && {
    ...drafted,
    structure: withChoices(
      withMade(
        { term: drafted.name, structure: drafted.structure } as TermKnowledge,
        drafted.undefined ?? [],
        known,
      ).structure!,
      words,
      choices,
      values,
      '',
      bounds,
    ),
  };
  // A concept it is made of not defined yet is a part unsaid (the server keeps it so), drawn
  // and kept as such until it is defined here.
  const found: DefinitionDraft | undefined = shaped;
  // The relations to make with it, for the picture's units until they are made.
  const making = newItems(words, choices, [
    ...(found ? [found.structure] : []),
    ...linked.flatMap((x) => x.structure ?? []),
  ]);
  const relationTypes = making.flatMap((c) => (c.kind === 'relation_type.add' ? [c.relation] : []));
  // Every concept named that nothing says yet, this one's and those defined here.
  const wanted = [
    ...new Set([...(drafted?.undefined ?? []), ...made.flatMap((m) => m.undefined)]),
  ].filter((w) => w.toLowerCase() !== name.trim().toLowerCase());
  const replaces = taken.some((w) => w.toLowerCase() === name.trim().toLowerCase());
  // What the engine reads of it as it is now (its words chosen, its values said), beside the
  // draft's others: read again whenever it changes, never what it was first read as (R03).
  const asName = name.trim() || '?';
  const asChange = found && definitionAdd(found, { name: asName, synonyms: '' }, new Date(0));
  const asTerm = asChange?.kind === 'term.add' ? asChange.term : undefined;
  const others = pendingTerms.filter((x) => x.term.toLowerCase() !== asName.toLowerCase());
  const reading = useQuery({
    queryKey: [
      'definition-draft-inferences',
      draft?.projectId,
      // Read against the knowledge as it is: another definition applied meanwhile is read too.
      snapshot.version,
      asName,
      JSON.stringify(asTerm?.structure ?? null),
      JSON.stringify([...linked, ...others].map((x) => [x.term, x.structure])),
    ],
    queryFn: () =>
      knowledgeApi.definitionInferences(draft!.projectId!, [...linked, ...others, asTerm!]),
    enabled: Boolean(open && draft?.projectId && asTerm?.structure),
  });
  const inferences = (reading.data ?? []).filter((i) => i.term === asName || i.other === asName);
  const self = (word: string) => word === asName;
  const contradicts = inferences.some((i) => i.kind === 'contradiction' && self(i.term));
  const confirmed = inferences.filter(
    (i) => i.kind === 'kind_of' && confirmedKeys.has(inferenceKey(i)),
  );
  const broader = confirmed.filter((i) => self(i.term)).map((i) => i.other);
  // A kept concept the engine reads as a kind of this one, confirmed: it says so after this.
  const narrower = confirmed.filter((i) => self(i.other)).map((i) => i.term);
  const save = () => {
    if (!draft || !found || !name.trim() || contradicts) return;
    // The named things and relations kept as new first, then the ones it is made of, each
    // after those it is made of in turn, so each is there when it is applied.
    for (const change of making) draft.add(change);
    for (const term of madeFirst(linked)) draft.add({ kind: 'term.add', term });
    const kept = broader.length ? { ...found, structure: { ...found.structure, broader } } : found;
    // Under its own name it is the one defined again (another name is a new one).
    const same = before && before.term.toLowerCase() === name.trim().toLowerCase();
    draft.add(definitionAdd(kept, { name, synonyms }, new Date(), same ? before : undefined));
    // Each on its latest version (one defined again in the draft is kept, in its place).
    for (const term of narrower) {
      const taken = kindOfChange(draft.changes, snapshot.terms ?? [], term, name.trim());
      if (!taken) continue;
      if (taken.index === null) draft.add(taken.change);
      else draft.replace(taken.index, taken.change);
    }
    close();
  };
  // Opened: a concept defined again starts from its other words as they are now.
  const begin = () => {
    setText(beforeMeaning);
    setSynonyms(beforeWords);
    setOpen(true);
  };
  if (!draft?.projectId) return null;
  return (
    <>
      {prominent ? (
        <Button onClick={begin}>
          <Sparkles size={15} aria-hidden="true" />
          {t('define.button')}
        </Button>
      ) : (
        <button
          type="button"
          className="edit-button define-button"
          aria-label={again ? t('define.againLabel', { name: again.name }) : undefined}
          onClick={begin}
        >
          <Sparkles size={13} aria-hidden="true" />
          {again ? t('define.again') : t('define.button')}
        </button>
      )}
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
              <Reading pending={read.isPending} error={read.error} />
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
                save();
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
                terms={[...linked, ...pendingTerms]}
                relationTypes={[...relationTypes, ...pendingKinds]}
              />
              <DefinitionInferences
                inferences={inferences}
                taken={confirmedKeys}
                name={name.trim()}
                onTake={(i) => setConfirmed((was) => new Set([...was, inferenceKey(i)]))}
              />
              <DefinitionWords
                words={words}
                choices={choices}
                uses={uses}
                values={values}
                bounds={bounds}
                onChoose={setSaid}
                onValue={setValues}
                onBound={setBounds}
              />
              {wanted.length > 0 && (
                <div className="define-next">
                  <span>{t('define.next')}</span>
                  {wanted.map((w) =>
                    pendingNamed(w) ? (
                      // In the draft already (defined before): linked, defined again there.
                      <span
                        key={w}
                        className="define-within"
                        data-made=""
                        title={t('define.inDraft')}
                      >
                        <Check size={13} aria-hidden="true" />
                        {w}
                      </span>
                    ) : named(w) ? (
                      <span key={w} className="define-within" data-made="">
                        <button
                          type="button"
                          className="define-within-edit"
                          aria-label={t('define.againLabel', { name: w })}
                          aria-pressed={defining === w}
                          onClick={() => setDefining((now) => (now === w ? null : w))}
                        >
                          <Check size={13} aria-hidden="true" />
                          {w}
                        </button>
                        <button
                          type="button"
                          className="define-within-remove"
                          aria-label={t('define.unmake', { name: w })}
                          onClick={() =>
                            setMade((was) =>
                              was.filter((m) => m.term.term.toLowerCase() !== w.toLowerCase()),
                            )
                          }
                        >
                          <X size={12} aria-hidden="true" />
                        </button>
                      </span>
                    ) : (
                      <button
                        key={w}
                        type="button"
                        className="define-within"
                        aria-pressed={defining === w}
                        onClick={() => setDefining((now) => (now === w ? null : w))}
                      >
                        <Plus size={13} aria-hidden="true" />
                        {w}
                      </button>
                    ),
                  )}
                </div>
              )}
              <AnimatePresence initial={false}>
                {defining && wanted.includes(defining) && (
                  <DefineWithin
                    key={defining}
                    projectId={draft.projectId}
                    name={defining}
                    before={made.find((m) => m.term.term.toLowerCase() === defining.toLowerCase())}
                    onCancel={() => setDefining(null)}
                    onDone={(m) => {
                      // Defined again: in place of what it was.
                      setMade((was) => [
                        ...was.filter(
                          (x) => x.term.term.toLowerCase() !== m.term.term.toLowerCase(),
                        ),
                        m,
                      ]);
                      setDefining(null);
                    }}
                  />
                )}
              </AnimatePresence>
              <p className="define-legend">
                <span data-state="applied">{t('define.state.applied')}</span>
                <span data-state="unknown">{t('define.state.unknown')}</span>
              </p>
              {found.structure.unmapped.length > 0 && (
                <p className="define-hint">{t('define.unknownHint')}</p>
              )}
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
                <Button type="submit" disabled={!name.trim() || contradicts}>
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

/** The model reading a sentence: its dots while it reads, its failure in words. */
function Reading({ pending, error }: { pending: boolean; error: unknown }) {
  const { t } = useTranslation('knowledge');
  return (
    <>
      {pending && (
        <div className="define-reading" role="status">
          <span className="define-dots" aria-hidden="true">
            <i />
            <i />
            <i />
          </span>
          {t('define.reading')}
        </div>
      )}
      {Boolean(error) && (
        <p className="field-error" role="alert">
          {jobError(error instanceof Error ? error.message : String(error))}
        </p>
      )}
    </>
  );
}

/** A concept the definition is made of, defined beneath its picture in one sentence: read
 * with its name, then drawn into the picture (no window of its own). */
function DefineWithin({
  projectId,
  name,
  before,
  onCancel,
  onDone,
}: {
  projectId: string;
  name: string;
  /** What it was defined as here before: defined again from it. */
  before?: Made;
  onCancel: () => void;
  onDone: (made: Made) => void;
}) {
  const { t } = useTranslation('knowledge');
  const [text, setText] = useState(before?.term.meaning ?? '');
  const [synonyms, setSynonyms] = useState(before?.term.synonyms.join(', ') ?? '');
  const sentence = useRef<HTMLTextAreaElement>(null);
  const read = useMutation({
    mutationFn: () => knowledgeApi.draftDefinition(projectId, { text: text.trim(), name }),
    onSuccess: (found: DefinitionDraft) =>
      onDone({
        term: asTerm(found, name, synonyms),
        undefined: found.undefined ?? [],
        vocabulary: found.vocabulary ?? [],
      }),
  });
  const go = () => {
    if (!read.isPending && text.trim() === before?.term.meaning && before) {
      // The same sentence: only its other words changed, nothing to read again.
      onDone({ ...before, term: { ...before.term, synonyms: wordsOf(synonyms) } });
      return;
    }
    if (text.trim().length > 1 && !read.isPending) read.mutate();
  };
  return (
    <motion.section
      className="define-inline"
      aria-label={t('define.titleWithin', { name })}
      // Faded and lifted in, never grown from no height: a field focused while it grew was
      // scrolled to inside it, its heading cut off above.
      initial={{ opacity: 0, y: -6 }}
      animate={{ opacity: 1, y: 0, transition: spring.gentle }}
      exit={{ opacity: 0, y: -6, transition: fade(0.14) }}
      onAnimationComplete={() => sentence.current?.focus({ preventScroll: true })}
    >
      <strong>{t('define.titleWithin', { name })}</strong>
      <textarea
        className="define-sentence"
        value={text}
        ref={sentence}
        rows={2}
        maxLength={1000}
        aria-label={t('define.sentenceWithin', { name })}
        placeholder={t('define.placeholderWithin', { name })}
        disabled={read.isPending}
        onChange={(event) => setText(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) {
            event.preventDefault();
            go();
          }
        }}
      />
      <label className="define-synonyms">
        <span>{t('editor.otherWords')}</span>
        <input
          value={synonyms}
          aria-label={t('define.synonymsWithin', { name })}
          placeholder={t('define.synonymsPlaceholder')}
          disabled={read.isPending}
          onChange={(event) => setSynonyms(event.target.value)}
        />
      </label>
      <Reading pending={read.isPending} error={read.error} />
      <div className="edit-actions">
        <Button variant="secondary" type="button" onClick={onCancel}>
          {t('editor.cancel')}
        </Button>
        <Button type="button" onClick={go} disabled={text.trim().length < 2 || read.isPending}>
          <Wand2 size={14} aria-hidden="true" />
          {t('define.read')}
        </Button>
      </div>
    </motion.section>
  );
}
