import { ArrowLeft, Download, Network, Sparkles } from 'lucide-react';
import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { motion } from 'motion/react';
import { useTranslation } from 'react-i18next';
import { KnowledgeLoader } from '../../components/KnowledgeLoader';
import { LoadError } from '../../components/LoadError';
import { spring } from '../../components/motion';
import {
  definitionParent,
  initialKnowledge,
  knowledgeApi,
  shown,
  type InferenceSaid,
  type KnowledgeSnapshot,
  type RelationType,
  type TermKnowledge,
} from '../../lib/knowledge';
import { ConceptDefineButton } from '../source/ConceptDefine';
import { DefinitionInferences } from '../source/DefinitionInferences';
import { DefinitionTree } from '../source/DefinitionTree';
import { DraftBar } from '../source/DraftBar';
import { DraftProvider, useDraft } from '../source/DraftContext';
import { kindOfChange } from '../source/knowledge-edits';
import '../source/definition.css';

/**
 * The concepts this project's people defined, as a source of its knowledge beside its
 * databases and documents: a sentence written here becomes one (drafted onto the catalog,
 * drawn, added to the draft and reviewed with its impact before it applies, as any edit),
 * and those defined are drawn as their definitions, each to be defined again.
 */
export function DefinitionsView({
  projectId,
  snapshot,
  error,
  onRetry,
  canEdit,
}: {
  projectId: string;
  /** The active knowledge; null when none is applied yet (a new project), undefined while
   * it is read. */
  snapshot: KnowledgeSnapshot | null | undefined;
  /** Why reading it failed (never its absence: that is a null snapshot). */
  error?: unknown;
  onRetry?: () => void;
  canEdit: boolean;
}) {
  const { t } = useTranslation('common');
  // Nothing applied yet is an empty knowledge to define the first concept on (the draft is
  // begun on it, version 0, as the server's is); a failed read is said as one, never empty.
  const empty = useMemo(() => initialKnowledge(projectId), [projectId]);
  const basis = snapshot === null ? empty : snapshot;
  if (!basis && error) return <LoadError error={error} onRetry={onRetry} />;
  if (!basis)
    return (
      <div className="definitions-loading">
        <KnowledgeLoader label={t('loading')} />
      </div>
    );
  return (
    <DraftProvider projectId={projectId} canApply={canEdit}>
      <Definitions projectId={projectId} snapshot={basis} canEdit={canEdit} />
    </DraftProvider>
  );
}

function Definitions({
  projectId,
  snapshot,
  canEdit,
}: {
  projectId: string;
  snapshot: KnowledgeSnapshot;
  canEdit: boolean;
}) {
  const { t } = useTranslation('knowledge');
  const draft = useDraft();
  const known = snapshot.terms ?? [];
  // A kind confirmed: the term again, said a kind of the other (its broader), into the draft.
  const takenKinds = new Set(
    (draft?.changes ?? []).flatMap((c) =>
      c.kind === 'term.add'
        ? (c.term.structure?.broader ?? []).map((b) => `kind_of|${c.term.term}|${b}`)
        : [],
    ),
  );
  // Onto its latest version: one defined again in the draft is kept, said a kind of it too.
  const take = (i: InferenceSaid) => {
    const taken = draft && kindOfChange(draft.changes, known, i.term, i.other);
    if (!taken) return;
    if (taken.index === null) draft.add(taken.change);
    else draft.replace(taken.index, taken.change);
  };
  // Those in the draft, not applied yet: drawn first, each in place of the one it redefines.
  const drafted = (draft?.changes ?? []).flatMap((c) => (c.kind === 'term.add' ? [c.term] : []));
  // What the engine reads of them, the draft's in place of those defined again: a kind of
  // which (offered), the same, no thing; read again when the draft changes, never offered of a
  // definition as it was (review R03). A kind taken into the draft is read without it, so it
  // is said taken rather than gone.
  const reread = drafted.map((x) =>
    x.structure ? { ...x, structure: { ...x.structure, broader: [] } } : x,
  );
  const inferences = useQuery({
    queryKey: [
      'definition-inferences',
      projectId,
      snapshot.version,
      JSON.stringify(reread.map((x) => [x.term, x.structure])),
    ],
    queryFn: () => knowledgeApi.definitionInferences(projectId, reread),
    enabled: [...known, ...drafted].some((x) => x.structure),
  });
  // Relations in the draft, not applied yet: their units for the pictures.
  const draftedKinds = (draft?.changes ?? []).flatMap((c) =>
    c.kind === 'relation_type.add' ? [c.relation] : [],
  );
  const waiting = new Set(drafted.map((x) => x.term));
  const terms = [
    ...[...drafted].reverse().map((term) => ({ term, pending: true })),
    ...[...known]
      .reverse()
      .filter((x) => !waiting.has(x.term))
      .map((term) => ({ term, pending: false })),
  ];
  const taken = known.map((x) => x.term);
  // One drawn at a time, beside the list: the one picked, or the newest put into the draft,
  // or the first. On a narrow window the list and the one picked take turns.
  const [picked, setPicked] = useState<string | null>(null);
  const [reading, setReading] = useState(false);
  const names = drafted.map((x) => x.term);
  const [seen, setSeen] = useState(names);
  if (names.join('\n') !== seen.join('\n')) {
    const added = names.find((x) => !seen.includes(x));
    setSeen(names);
    if (added) setPicked(added);
  }
  const current = terms.find((x) => x.term.term === picked) ?? terms[0];
  const said = (term: (typeof terms)[number]['term']) =>
    shown({
      label: term.term,
      description: term.meaning,
      synonyms: term.synonyms,
      i18n: term.i18n,
    });
  const all = inferences.data ?? [];
  const about = (name: string) => all.filter((i) => i.term === name || i.other === name);
  return (
    <div className="definitions-view" data-reading={reading || undefined}>
      <header className="definitions-head">
        {canEdit && (
          <span className="definitions-start-mark" aria-hidden="true">
            <Sparkles size={18} />
          </span>
        )}
        <div className="definitions-head-text">
          {canEdit && <p>{t('define.lead')}</p>}
          {known.some((x) => x.structure) && (
            <div className="definitions-export">
              <span>{t('define.export.lead')}</span>
              {(['owl', 'shacl'] as const).map((form) => (
                <button
                  key={form}
                  type="button"
                  className="definitions-export-button"
                  onClick={async () => {
                    const text = await knowledgeApi.exportDefinitions(projectId, form);
                    const link = document.createElement('a');
                    link.href = URL.createObjectURL(new Blob([text], { type: 'text/turtle' }));
                    link.download = `definitions-${form}.ttl`;
                    link.click();
                    URL.revokeObjectURL(link.href);
                  }}
                >
                  <Download size={12} aria-hidden="true" />
                  {t(`define.export.${form}`)}
                </button>
              ))}
            </div>
          )}
        </div>
        {canEdit && <ConceptDefineButton snapshot={snapshot} taken={taken} prominent />}
      </header>
      {terms.length === 0 || !current ? (
        <div className="definitions-empty">
          <p>{t('define.empty')}</p>
          <ul>
            {(['example1', 'example2', 'example3'] as const).map((key) => (
              <li key={key}>{t(`define.${key}`)}</li>
            ))}
          </ul>
        </div>
      ) : (
        <div className="definitions-body">
          <nav className="definitions-index" aria-label={t('define.section')}>
            <span className="definitions-index-title">
              {t('define.section')} <em>{terms.length}</em>
            </span>
            <ul>
              {terms.map(({ term, pending }) => {
                const words = said(term);
                const inferred = about(term.term).length;
                return (
                  <li key={`${pending ? 'draft' : 'kept'}:${term.term}`}>
                    <button
                      type="button"
                      className="definitions-index-item"
                      aria-current={term.term === current.term.term || undefined}
                      data-pending={pending || undefined}
                      onClick={() => {
                        setPicked(term.term);
                        setReading(true);
                      }}
                    >
                      <span className="definitions-index-name">
                        <strong>{words.label || term.term}</strong>
                        {pending && <em className="definitions-pending">{t('define.pending')}</em>}
                        {inferred > 0 && (
                          <span
                            className="definitions-index-inferred"
                            title={t('define.inferred.title')}
                          >
                            <Network size={11} aria-hidden="true" />
                            {inferred}
                          </span>
                        )}
                      </span>
                      <span className="definitions-index-meaning">{words.description}</span>
                    </button>
                  </li>
                );
              })}
            </ul>
          </nav>
          <Detail
            key={`${current.pending ? 'draft' : 'kept'}:${current.term.term}`}
            {...current}
            said={said(current.term)}
            snapshot={snapshot}
            canEdit={canEdit}
            drafted={drafted}
            draftedKinds={draftedKinds}
            inferences={about(current.term.term)}
            taken={takenKinds}
            onTake={canEdit ? take : undefined}
            onBack={() => setReading(false)}
          />
        </div>
      )}
      <DraftBar projectId={projectId} snapshot={snapshot} />
    </div>
  );
}

/** The one picked, drawn whole: its name, its picture, its other words, what is inferred of it. */
function Detail({
  term,
  pending,
  said,
  snapshot,
  canEdit,
  drafted,
  draftedKinds,
  inferences,
  taken,
  onTake,
  onBack,
}: {
  term: TermKnowledge;
  pending: boolean;
  said: ReturnType<typeof shown>;
  snapshot: KnowledgeSnapshot;
  canEdit: boolean;
  drafted: TermKnowledge[];
  draftedKinds: RelationType[];
  inferences: InferenceSaid[];
  taken: Set<string>;
  onTake?: (inference: InferenceSaid) => void;
  onBack: () => void;
}) {
  const { t } = useTranslation('knowledge');
  const name = said.label || term.term;
  return (
    <motion.article
      className="definitions-detail"
      data-pending={pending || undefined}
      aria-label={name}
      initial={{ opacity: 0, x: 8 }}
      animate={{ opacity: 1, x: 0, transition: spring.gentle }}
    >
      <button type="button" className="definitions-back" onClick={onBack}>
        <ArrowLeft size={14} aria-hidden="true" />
        {t('define.section')}
      </button>
      <div className="definitions-item-head">
        <h3>{name}</h3>
        {pending ? (
          <em className="definitions-pending">{t('define.pending')}</em>
        ) : (
          canEdit && (
            <ConceptDefineButton
              snapshot={snapshot}
              taken={[term.term]}
              again={{ name: term.term, meaning: term.meaning }}
            />
          )
        )}
      </div>
      {term.structure && <p className="definitions-meaning">{said.description}</p>}
      {term.structure ? (
        <DefinitionTree
          name={name}
          structure={term.structure}
          parent={definitionParent(snapshot, term.structure.table)}
          snapshot={snapshot}
          terms={drafted}
          relationTypes={draftedKinds}
        />
      ) : (
        <p className="definitions-meaning">{said.description}</p>
      )}
      {said.synonyms.length > 0 && (
        <p className="chips">
          {said.synonyms.map((s) => (
            <span key={s}>{s}</span>
          ))}
        </p>
      )}
      <DefinitionInferences inferences={inferences} taken={taken} onTake={onTake} />
    </motion.article>
  );
}
