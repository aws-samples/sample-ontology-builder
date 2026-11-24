import { Download, Sparkles } from 'lucide-react';
import { useQuery } from '@tanstack/react-query';
import { motion } from 'motion/react';
import { useTranslation } from 'react-i18next';
import { spring } from '../../components/motion';
import {
  definitionParent,
  knowledgeApi,
  shown,
  type InferenceSaid,
  type KnowledgeSnapshot,
} from '../../lib/knowledge';
import { ConceptDefineButton } from '../source/ConceptDefine';
import { DefinitionInferences } from '../source/DefinitionInferences';
import { DefinitionTree } from '../source/DefinitionTree';
import { DraftBar } from '../source/DraftBar';
import { DraftProvider, useDraft } from '../source/DraftContext';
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
  canEdit,
}: {
  projectId: string;
  snapshot: KnowledgeSnapshot | undefined;
  canEdit: boolean;
}) {
  const { t } = useTranslation('common');
  if (!snapshot) return <p className="page-status">{t('loading')}</p>;
  return (
    <DraftProvider projectId={projectId} canApply={canEdit}>
      <Definitions projectId={projectId} snapshot={snapshot} canEdit={canEdit} />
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
  // What the engine reads of those kept: a kind of which (offered), the same, no thing.
  const inferences = useQuery({
    queryKey: ['definition-inferences', projectId, snapshot.version],
    queryFn: () => knowledgeApi.definitionInferences(projectId),
    enabled: known.some((x) => x.structure),
  });
  // A kind confirmed: the term again, said a kind of the other (its broader), into the draft.
  const takenKinds = new Set(
    (draft?.changes ?? []).flatMap((c) =>
      c.kind === 'term.add'
        ? (c.term.structure?.broader ?? []).map((b) => `kind_of|${c.term.term}|${b}`)
        : [],
    ),
  );
  const take = (i: InferenceSaid) => {
    const term = known.find((x) => x.term === i.term);
    if (!term?.structure || !draft) return;
    draft.add({
      kind: 'term.add',
      term: {
        ...term,
        structure: {
          ...term.structure,
          broader: [...new Set([...(term.structure.broader ?? []), i.other])],
        },
      },
    });
  };
  // Those in the draft, not applied yet: drawn first, each in place of the one it redefines.
  const drafted = (draft?.changes ?? []).flatMap((c) => (c.kind === 'term.add' ? [c.term] : []));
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
  return (
    <div className="definitions-view">
      {canEdit && (
        <div className="definitions-start">
          <span className="definitions-start-mark" aria-hidden="true">
            <Sparkles size={18} />
          </span>
          <p>{t('define.lead')}</p>
          <ConceptDefineButton snapshot={snapshot} taken={taken} prominent />
        </div>
      )}
      {terms.length === 0 ? (
        <div className="definitions-empty">
          <p>{t('define.empty')}</p>
          <ul>
            {(['example1', 'example2', 'example3'] as const).map((key) => (
              <li key={key}>{t(`define.${key}`)}</li>
            ))}
          </ul>
        </div>
      ) : (
        <ul className="definitions-list">
          {terms.map(({ term, pending }, i) => {
            const said = shown({
              label: term.term,
              description: term.meaning,
              synonyms: term.synonyms,
              i18n: term.i18n,
            });
            return (
              <motion.li
                key={`${pending ? 'draft' : 'kept'}:${term.term}`}
                className="definitions-item"
                data-pending={pending || undefined}
                initial={{ opacity: 0, y: 8 }}
                animate={{ opacity: 1, y: 0, transition: { ...spring.gentle, delay: i * 0.04 } }}
              >
                <div className="definitions-item-head">
                  <strong>{said.label || term.term}</strong>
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
                {term.structure ? (
                  <DefinitionTree
                    name={said.label || term.term}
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
              </motion.li>
            );
          })}
        </ul>
      )}
      {known.some((x) => x.structure) && (
        <div className="definitions-export">
          <span>{t('define.export.lead')}</span>
          {(['owl', 'shacl'] as const).map((form) => (
            <button
              key={form}
              type="button"
              className="edit-button"
              onClick={async () => {
                const text = await knowledgeApi.exportDefinitions(projectId, form);
                const link = document.createElement('a');
                link.href = URL.createObjectURL(new Blob([text], { type: 'text/turtle' }));
                link.download = `definitions-${form}.ttl`;
                link.click();
                URL.revokeObjectURL(link.href);
              }}
            >
              <Download size={13} aria-hidden="true" />
              {t(`define.export.${form}`)}
            </button>
          ))}
        </div>
      )}
      <DefinitionInferences
        inferences={inferences.data ?? []}
        taken={takenKinds}
        onTake={canEdit ? take : undefined}
      />
      <DraftBar projectId={projectId} snapshot={snapshot} />
    </div>
  );
}
