import { keepPreviousData, useMutation, useQuery } from '@tanstack/react-query';
import { ArrowLeft, Check, Plus, Sparkles, Wand2, X } from 'lucide-react';
import { AnimatePresence, motion } from 'motion/react';
import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import { fade, spring } from '../../components/motion';
import { jobError } from '../../lib/jobs';
import {
  knowledgeApi,
  type Change,
  type DefinitionDraft,
  type DefinitionStructure,
  type DraftWord,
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
import {
  draftedDefinitions,
  forInference,
  nameKey,
  sameName,
  termNamed,
} from './drafted-definitions';
import { draftedTerm } from './knowledge-draft';
import { definitionAdd, kindOfChange, words as wordsOf } from './knowledge-edits';

/** How a definition is said, as a frame of its parts in the picture's marks ("개념 이름은(는)
 * 무엇의 한 종류 중 조건인 것"), the language's own order (define.composer.frame). */
function DefinitionFrame({ shown }: { shown: boolean }) {
  const { t } = useTranslation('knowledge');
  // Each slot said as a mark the frame is split at, its words and its part beside.
  const parts = t('define.composer.frame', {
    name: '\u0000name\u0000',
    kind: '\u0000kind\u0000',
    condition: '\u0000condition\u0000',
  }).split('\u0000');
  const slots: Record<string, [string, string]> = {
    name: [t('define.composer.slotName'), 'self'],
    kind: [t('define.composer.slotKind'), 'uses'],
    condition: [t('define.composer.slotCondition'), 'applied'],
  };
  return (
    <div className="define-frame" aria-hidden="true" data-hidden={!shown || undefined}>
      {parts.map((part, i) =>
        slots[part] ? (
          <span key={i} className="define-frame-slot" data-state={slots[part][1]}>
            {slots[part][0]}
          </span>
        ) : (
          part && <span key={i}>{part}</span>
        ),
      )}
    </div>
  );
}

/** A concept defined within another's window: the term it will be, and the concepts its own
 * sentence named that nothing says yet (to define next, as the first one's). */
type Made = { term: TermKnowledge; undefined: string[]; vocabulary: DraftWord[] };

/** The one being defined, as the engine is sent it beside the others: never by the name
 * typed, so what is read of it (and a kind of it confirmed) stays its own while it is named
 * or renamed. DefinitionInferences says it by the name. */
const SELF = '?';

/** The defined concepts a structure's relations relate it to (each a relation's target). */
const relatedTerms = (structure: TermKnowledge['structure']) =>
  (structure?.relations ?? []).flatMap((r) => (r.target_kind === 'term' ? [r.target] : []));

/** Each word once, whatever its case (the first said). */
function distinct(words: string[]): string[] {
  const seen = new Set<string>();
  return words.filter((w) => !seen.has(nameKey(w)) && Boolean(seen.add(nameKey(w))));
}

/** `term` referring to those of `made` its sentence named (`wanted`), by a name or another
 * word of one: each it is made of in its `uses` (by its name), its words no longer left
 * unsaid. One a relation of it relates it to is that relation's target alone, never a plain
 * use besides it ("소비상권 근처" is near one, not one itself), as when the word names one
 * defined before (concept_definitions._with_words). */
function withMade(term: TermKnowledge, wanted: string[], made: Made[]): TermKnowledge {
  const structure = term.structure;
  if (!structure) return term;
  const terms = made.map((m) => m.term);
  const mine = wanted.flatMap((word) => {
    const named = termNamed(terms, word);
    return named ? [{ word, name: named.term }] : [];
  });
  if (!mine.length) return term;
  const related = new Set(
    relatedTerms(structure).map((x) => nameKey(termNamed(terms, x)?.term ?? x)),
  );
  return {
    ...term,
    structure: {
      ...structure,
      uses: [
        ...new Set([
          ...(structure.uses ?? []),
          ...mine.filter((x) => !related.has(nameKey(x.name))).map((x) => x.name),
        ]),
      ],
      // A part holding its name ("소비상권이 아닌") is no part it says: only the name itself.
      unmapped: structure.unmapped.filter(
        (u) => !mine.some((x) => sameName(u, x.word) || sameName(u, x.name)),
      ),
    },
  };
}

/** Those of `terms` a structure reaches: each it is made of or related to, and theirs in
 * turn. One no longer reached (its word written out of the sentence, or the one it was made
 * under taken out) is none of the definition's. */
function reached(structure: DefinitionStructure, terms: TermKnowledge[]): TermKnowledge[] {
  const out: TermKnowledge[] = [];
  const waiting = [...(structure.uses ?? []), ...relatedTerms(structure)];
  while (waiting.length) {
    const term = termNamed(terms, waiting.shift()!);
    if (!term || out.includes(term)) continue;
    out.push(term);
    waiting.push(...(term.structure?.uses ?? []), ...relatedTerms(term.structure));
  }
  return out;
}

/** `terms` with each after those of them it is made of (`uses`) or related to (a relation's
 * target), deepest first: each is there when the next is applied. */
function madeFirst(terms: TermKnowledge[]): TermKnowledge[] {
  const out: TermKnowledge[] = [];
  const visit = (term: TermKnowledge, path: string[]) => {
    if (out.includes(term) || path.includes(term.term)) return;
    for (const used of [...(term.structure?.uses ?? []), ...relatedTerms(term.structure)]) {
      const inner = termNamed(terms, used);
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

/** `value` once it has stayed so for `ms`: what is read on every change (each keystroke in
 * a value) is read once it settles. The first, and none, are at once. */
function useSettled<T>(value: T | null, ms: number): T | null {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    if (Object.is(value, settled)) return;
    const id = setTimeout(() => setSettled(value), value === null || settled === null ? 0 : ms);
    return () => clearTimeout(id);
  }, [value, settled, ms]);
  return settled;
}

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
      snapshot.terms?.find((x) => sameName(x.term, again.name)))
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
  // The word being defined beneath the picture.
  const [defining, setDefining] = useState<string | null>(null);
  // What the person said its named things and relations are (DefinitionWords).
  const [said, setSaid] = useState<WordChoices>({});
  // The value each use of a relation holds, by the use.
  const [values, setValues] = useState<UseValues>({});
  // How each use's value bounds it, by the use.
  const [bounds, setBounds] = useState<UseBounds>({});
  // The kinds the engine inferred that the person confirmed (DefinitionInferences).
  const [confirmedKeys, setConfirmed] = useState<Set<string>>(new Set());
  // Closing asked while there is work to lose: asked first, never dropped at a key.
  const [leaving, setLeaving] = useState(false);
  // The word whose chip takes the focus once it is drawn (after defining it beneath).
  const focusChip = useRef<string | null>(null);
  const chips = useRef<HTMLDivElement>(null);
  const read = useMutation({
    mutationFn: () =>
      knowledgeApi.draftDefinition(draft!.projectId!, {
        text: text.trim(),
        ...(again ? { name: again.name } : {}),
      }),
  });
  // Its callback the call's own: a read the window was closed on (reset) says nothing.
  const readSentence = () =>
    read.mutate(undefined, { onSuccess: (found) => setName(again?.name ?? found.name) });
  // What was said of a sentence's reading (its words, values, bounds, kinds confirmed): of
  // that reading alone, never carried onto the next one's (U07).
  const forgetReading = () => {
    setDefining(null);
    setSaid({});
    setValues({});
    setBounds({});
    setConfirmed(new Set());
  };
  const close = () => {
    setOpen(false);
    setLeaving(false);
    setText(beforeMeaning);
    setName(again?.name ?? '');
    setSynonyms(beforeWords);
    setMade([]);
    forgetReading();
    read.reset();
  };
  const rewrite = () => {
    forgetReading();
    read.reset();
  };
  // A read made or waited for, or a concept defined beneath it, is work a close would lose.
  const unsaved = Boolean(read.data) || read.isPending || made.length > 0;
  const askClose = () => {
    if (leaving) setLeaving(false);
    else if (unsaved) setLeaving(true);
    else close();
  };
  useEffect(() => {
    const word = focusChip.current;
    if (!word) return;
    const chip = [...(chips.current?.querySelectorAll<HTMLElement>('[data-word]') ?? [])].find(
      (x) => x.dataset.word === word,
    );
    if (!chip) return;
    focusChip.current = null;
    (chip.querySelector<HTMLElement>('button') ?? chip).focus();
  });
  const drafted = read.data;
  // What the draft holds already, not applied yet (defined here before, or in another window):
  // a word naming one is that one, linked, never defined or made again.
  const changes = draft?.changes ?? [];
  const inDraft = draftedDefinitions(changes);
  const pendingTerms = inDraft.terms.filter(
    (x) => !made.some((m) => sameName(m.term.term, x.term)),
  );
  const known: Made[] = [
    ...made,
    ...pendingTerms.map((term) => ({ term, undefined: [], vocabulary: [] })),
  ];
  const madeFor = (word: string) => {
    const term = termNamed(
      made.map((m) => m.term),
      word,
    );
    return made.find((m) => m.term === term);
  };
  const pendingNamed = (word: string) => Boolean(termNamed(pendingTerms, word));
  // Each defined here refers to those defined here its own sentence named (two levels down).
  const madeLinked = made.map((m) => withMade(m.term, m.undefined, known));
  // What it is, with the concepts defined here referred to (`uses`), their words no longer
  // left unsaid.
  const shaped =
    drafted &&
    withMade(
      { term: drafted.name, structure: drafted.structure } as TermKnowledge,
      drafted.undefined ?? [],
      known,
    ).structure!;
  // Only those it still reaches are its: one its sentence no longer names (written again),
  // or made under one taken out, is neither drawn nor put into the draft (U01).
  const reaches = shaped ? reached(shaped, madeLinked) : [];
  const own = made.filter((_, i) => reaches.includes(madeLinked[i]));
  // Its named things and relations, and those of each defined here, as the person said.
  const words = namedWords([...(drafted?.vocabulary ?? []), ...own.flatMap((m) => m.vocabulary)]);
  const choices = firstChoices(words, said, inDraft.items);
  const linked = termsWithChoices(
    madeLinked.filter((x) => reaches.includes(x)),
    words,
    choices,
    values,
    bounds,
  );
  // Every use of a relation, each with its own value: this one's and each defined here.
  const uses: RelationUse[] = [
    ...(drafted?.structure.relations ?? []).map((relation) => ({ owner: '', relation })),
    ...own.flatMap((m) =>
      (m.term.structure?.relations ?? []).map((relation) => ({ owner: m.term.term, relation })),
    ),
  ].map((u) => ({ ...u, key: relationUseKey(u.owner, u.relation) }));
  // A concept it is made of not defined yet is a part unsaid (the server keeps it so), drawn
  // and kept as such until it is defined here.
  const found: DefinitionDraft | undefined = drafted &&
    shaped && {
      ...drafted,
      structure: withChoices(shaped, words, choices, values, '', bounds),
    };
  // The relations to make with it, for the picture's units until they are made.
  const making = newItems(words, choices, [
    ...(found ? [found.structure] : []),
    ...linked.flatMap((x) => x.structure ?? []),
  ]);
  const relationTypes = making.flatMap((c) => (c.kind === 'relation_type.add' ? [c.relation] : []));
  // Every concept named that nothing says yet, this one's and those defined here.
  const wanted = distinct([
    ...(drafted?.undefined ?? []),
    ...own.flatMap((m) => m.undefined),
  ]).filter((w) => !sameName(w, name));
  // A name kept already is replaced; one only the draft holds is defined again in its place.
  const replaces = taken.some((w) => sameName(w, name))
    ? 'kept'
    : name.trim() && draftedTerm(changes, name.trim())
      ? 'drafted'
      : null;
  // What the engine reads of it as it is now (its words chosen, its values said), beside the
  // draft's others: read again once a change settles, never what it was first read as (R03).
  const others = pendingTerms.filter((x) => !sameName(x.term, name));
  const selfChange = found && definitionAdd(found, { name: SELF, synonyms: '' }, new Date(0));
  const self = selfChange?.kind === 'term.add' ? selfChange.term : undefined;
  // Defined again (a name kept, or one the draft holds): the one it replaces is read no more
  // beside it, sent as "?" (review N07: never "a kind of itself").
  const replacing = replaces ? [name.trim()] : [];
  const asked = self?.structure
    ? JSON.stringify({ drafted: forInference([...linked, ...others, self]), replacing })
    : null;
  const settled = useSettled(open ? asked : null, 300);
  const reading = useQuery({
    queryKey: [
      'definition-draft-inferences',
      draft?.projectId,
      // Read against the knowledge as it is: another definition applied meanwhile is read too.
      snapshot.version,
      settled,
    ],
    queryFn: () => {
      const sent = JSON.parse(settled!) as { drafted: TermKnowledge[]; replacing: string[] };
      return knowledgeApi.definitionInferences(draft!.projectId!, sent.drafted, sent.replacing);
    },
    enabled: Boolean(open && draft?.projectId && settled),
    // What was read stays drawn while it is read again (no block gone and back), not taken.
    placeholderData: keepPreviousData,
  });
  // Not read as it is yet: what is drawn is of the one before, nothing to confirm or save on.
  const checking = asked !== null && (settled !== asked || reading.isFetching);
  const inferences = (reading.data ?? []).filter((i) => i.term === SELF || i.other === SELF);
  const contradicts = inferences.some((i) => i.kind === 'contradiction' && i.term === SELF);
  const confirmed = inferences.filter(
    (i) => i.kind === 'kind_of' && confirmedKeys.has(inferenceKey(i)),
  );
  const broader = confirmed.filter((i) => i.term === SELF).map((i) => i.other);
  // A kept concept the engine reads as a kind of this one, confirmed: it says so after this.
  const narrower = confirmed.filter((i) => i.other === SELF).map((i) => i.term);
  const blocked = !name.trim() || contradicts || checking || reading.isError;
  const save = () => {
    if (!draft || !found || blocked) return;
    const named = name.trim();
    const kept = broader.length ? { ...found, structure: { ...found.structure, broader } } : found;
    // Under its own name it is the one defined again (another name is a new one).
    const same = before && sameName(before.term, named);
    const main = definitionAdd(kept, { name, synonyms }, new Date(), same ? before : undefined);
    // The named things and relations kept as new first, then the ones it is made of, each
    // after those it is made of in turn, so each is there when it is applied.
    const first: Change[] = [
      ...making,
      ...madeFirst(linked).map((term): Change => ({ kind: 'term.add', term })),
    ];
    // Each on its latest version (one defined again in the draft is kept, in its place).
    const kinds = narrower.flatMap((term) => {
      const kind = kindOfChange(draft.changes, snapshot.terms ?? [], term, named);
      return kind ? [kind] : [];
    });
    for (const kind of kinds) if (kind.index !== null) draft.replace(kind.index, kind.change);
    // An edit of it in the draft is of the version this one replaces: taken out, never
    // applied over the new one (review M08). A name the draft holds is defined again in its
    // place, never held twice (U10). Last place first, so no place moves before it is used.
    const replaced = draftedTerm(draft.changes, named);
    const steps: [number, Change[]][] = draft.changes.flatMap((change, at): [number, Change[]][] =>
      change.kind === 'term.update' && sameName(change.term, named) ? [[at, []]] : [],
    );
    if (replaced) steps.push([replaced.index, [...first, main]]);
    for (const [at, put] of steps.sort((a, b) => b[0] - a[0])) draft.replace(at, put);
    if (!replaced) for (const change of [...first, main]) draft.add(change);
    for (const kind of kinds) if (kind.index === null) draft.add(kind.change);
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
      <Dialog open={open} title={t('define.title')} onClose={askClose} className="define-dialog">
        {/* One region, there from the start, says the reading and its end (a region drawn
            with its words already in it is not reliably read out). */}
        <p className="visually-hidden" role="status">
          {read.isPending
            ? t('define.reading')
            : drafted
              ? t('define.readDone', { name: again?.name ?? (drafted.name || t('define.unnamed')) })
              : ''}
        </p>
        {leaving && (
          <div className="define-leave" role="group" aria-label={t('define.leave.ask')}>
            <p>{t('define.leave.ask')}</p>
            <Button variant="secondary" type="button" autoFocus onClick={() => setLeaving(false)}>
              {t('define.leave.keep')}
            </Button>
            <Button variant="danger" type="button" onClick={close}>
              {t('define.leave.discard')}
            </Button>
          </div>
        )}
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
                if (text.trim().length > 1 && !read.isPending) readSentence();
              }}
            >
              <p className="define-lead">{t('define.lead')}</p>
              {/* One sentence, said as one: a line to write it on, read from its end. */}
              <div className="define-composer" data-busy={read.isPending || undefined}>
                {/* Said as a definition is: the concept, equivalent to what the sentence says. */}
                <span className="define-composer-class" aria-hidden="true">
                  <span className="define-composer-node" />
                  {t('define.composer.concept')}
                  <span className="define-composer-eq">≡</span>
                </span>
                {/* Nothing written yet: how a definition is said, faint, on its own line under
                    the one written on (hidden, never taken away, as one writes: the window
                    keeps its height; on the line itself a two-line placeholder ran into it). */}
                <DefinitionFrame shown={!text} />
                <textarea
                  className="define-sentence define-composer-input"
                  value={text}
                  autoFocus
                  rows={1}
                  maxLength={1000}
                  aria-label={t('define.sentence')}
                  placeholder={t('define.placeholder')}
                  // Read only while it is read, never disabled: the focus stays where it is.
                  readOnly={read.isPending}
                  aria-busy={read.isPending || undefined}
                  onChange={(event) => setText(event.target.value)}
                  onKeyDown={(event) => {
                    if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) {
                      event.preventDefault();
                      event.currentTarget.form?.requestSubmit();
                    }
                  }}
                />
                <Button
                  type="submit"
                  className="define-composer-go"
                  disabled={text.trim().length < 2}
                  aria-disabled={read.isPending || undefined}
                >
                  <Wand2 size={14} aria-hidden="true" />
                  {t('define.read')}
                </Button>
              </div>
              {/* Sentences to write like, one press to start from; always here, so the
                  window keeps its size as one writes. */}
              <div className="define-examples">
                <span>{t('define.tryLike')}</span>
                {(['example1', 'example2', 'example3'] as const).map((key) => (
                  <button
                    key={key}
                    type="button"
                    className="define-example"
                    onClick={() => setText(t(`define.${key}`))}
                  >
                    {t(`define.${key}`)}
                  </button>
                ))}
              </div>
              {/* What it is read into: the parts the picture draws, in its own marks. */}
              <div className="define-legend define-composer-parts">
                <strong>{t('define.composer.parts')}</strong>
                <span data-state="applied">{t('define.composer.condition')}</span>
                <span data-state="uses">{t('define.composer.uses')}</span>
                <span data-state="relation">{t('define.composer.relation')}</span>
                <span data-state="individual">{t('define.composer.individual')}</span>
                <span data-state="unknown">{t('define.composer.unsaid')}</span>
              </div>
              <Reading pending={read.isPending} error={read.error} />
              <div className="define-composer-foot">
                <small>{t('define.shortcut')}</small>
                <Button variant="secondary" type="button" onClick={askClose}>
                  {t('editor.cancel')}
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
                  // What was read is reviewed from its name: the focus goes there.
                  autoFocus
                  maxLength={120}
                  placeholder={t('define.namePlaceholder')}
                  onChange={(event) => setName(event.target.value)}
                />
              </label>
              {replaces && (
                <p className="field-hint">
                  {t(replaces === 'kept' ? 'editor.termReplaces' : 'define.replacesDraft')}
                </p>
              )}
              <DefinitionTree
                name={name.trim()}
                structure={found.structure}
                parent={found.parent}
                snapshot={snapshot}
                terms={[...linked, ...pendingTerms]}
                relationTypes={[...relationTypes, ...inDraft.kinds]}
              />
              <div className="define-inferred-wrap" data-checking={checking || undefined}>
                <DefinitionInferences
                  inferences={inferences}
                  taken={confirmedKeys}
                  name={name.trim()}
                  onTake={
                    checking
                      ? undefined
                      : (i) => setConfirmed((was) => new Set([...was, inferenceKey(i)]))
                  }
                />
              </div>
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
                <div className="define-next" ref={chips}>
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
                    ) : madeFor(w) ? (
                      <span key={w} className="define-within" data-made="" data-word={w}>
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
                          onClick={() => {
                            const gone = madeFor(w);
                            setMade((was) => was.filter((m) => m !== gone));
                            if (defining === w) setDefining(null);
                            focusChip.current = w;
                          }}
                        >
                          <X size={12} aria-hidden="true" />
                        </button>
                      </span>
                    ) : (
                      <button
                        key={w}
                        type="button"
                        className="define-within"
                        data-word={w}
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
                    name={madeFor(defining)?.term.term ?? defining}
                    before={madeFor(defining)}
                    onCancel={() => {
                      focusChip.current = defining;
                      setDefining(null);
                    }}
                    onDone={(m) => {
                      // Defined again: in place of what it was.
                      setMade((was) => [
                        ...was.filter((x) => !sameName(x.term.term, m.term.term)),
                        m,
                      ]);
                      focusChip.current = defining;
                      setDefining(null);
                    }}
                  />
                )}
              </AnimatePresence>
              <p className="define-legend">
                {(['applied', 'uses', 'relation', 'unknown'] as const).map((state) => (
                  <span key={state} data-state={state}>
                    {t(`define.state.${state}`)}
                  </span>
                ))}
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
              {reading.isError && !checking && (
                <p className="field-error" role="alert">
                  {t('define.inferred.failed')}{' '}
                  <button
                    type="button"
                    className="define-word-offer"
                    onClick={() => void reading.refetch()}
                  >
                    {t('define.inferred.retry')}
                  </button>
                </p>
              )}
              <div className="edit-actions">
                <span className="define-check" role="status">
                  {checking ? t('define.inferred.checking') : ''}
                </span>
                <Button variant="secondary" type="button" onClick={rewrite}>
                  <ArrowLeft size={14} aria-hidden="true" />
                  {t('define.rewrite')}
                </Button>
                <Button type="submit" disabled={blocked}>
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

/** The model reading a sentence: its dots while it reads, its failure in words (said aloud
 * by the region of the window it is read in). */
function Reading({ pending, error }: { pending: boolean; error: unknown }) {
  const { t } = useTranslation('knowledge');
  return (
    <>
      {pending && (
        <div className="define-reading" aria-hidden="true">
          <span className="define-dots">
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
  // Done, cancelled or gone (the window closed): a reading that comes back after is no
  // one's (U02), and its leaving takes no focus.
  const live = useRef(true);
  const entered = useRef(false);
  useEffect(() => {
    live.current = true;
    return () => {
      live.current = false;
    };
  }, []);
  const read = useMutation({
    mutationFn: () => knowledgeApi.draftDefinition(projectId, { text: text.trim(), name }),
  });
  const done = (made: Made) => {
    live.current = false;
    onDone(made);
  };
  const go = () => {
    if (read.isPending) return;
    if (text.trim() === before?.term.meaning && before) {
      // The same sentence: only its other words changed, nothing to read again.
      done({ ...before, term: { ...before.term, synonyms: wordsOf(synonyms) } });
      return;
    }
    if (text.trim().length < 2) return;
    // The callback the call's own, never the mutation's: dropped when this is taken away.
    read.mutate(undefined, {
      onSuccess: (found) => {
        if (!live.current) return;
        done({
          term: asTerm(found, name, synonyms),
          undefined: found.undefined ?? [],
          vocabulary: found.vocabulary ?? [],
        });
      },
    });
  };
  const cancel = () => {
    live.current = false;
    onCancel();
  };
  return (
    <motion.section
      className="define-inline"
      aria-label={t('define.titleWithin', { name })}
      aria-busy={read.isPending || undefined}
      // Faded and lifted in, never grown from no height: a field focused while it grew was
      // scrolled to inside it, its heading cut off above.
      initial={{ opacity: 0, y: -6 }}
      animate={{ opacity: 1, y: 0, transition: spring.gentle }}
      exit={{ opacity: 0, y: -6, transition: fade(0.14) }}
      // Its sentence focused once it is in, never again as it leaves (its leaving's end would
      // take the focus from the word it went back to, then drop it to the page).
      onAnimationComplete={() => {
        if (entered.current || !live.current) return;
        entered.current = true;
        sentence.current?.focus({ preventScroll: true });
      }}
    >
      <strong>{t('define.titleWithin', { name })}</strong>
      <span className="visually-hidden" role="status">
        {read.isPending ? t('define.reading') : ''}
      </span>
      <textarea
        className="define-sentence"
        value={text}
        ref={sentence}
        rows={2}
        maxLength={1000}
        aria-label={t('define.sentenceWithin', { name })}
        placeholder={t('define.placeholderWithin', { name })}
        readOnly={read.isPending}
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
          readOnly={read.isPending}
          onChange={(event) => setSynonyms(event.target.value)}
        />
      </label>
      <Reading pending={read.isPending} error={read.error} />
      <div className="edit-actions">
        <Button variant="secondary" type="button" onClick={cancel}>
          {t('editor.cancel')}
        </Button>
        <Button
          type="button"
          onClick={go}
          disabled={text.trim().length < 2}
          aria-disabled={read.isPending || undefined}
        >
          <Wand2 size={14} aria-hidden="true" />
          {t('define.read')}
        </Button>
      </div>
    </motion.section>
  );
}
