import { Sparkles } from 'lucide-react';
import { motion } from 'motion/react';
import { useTranslation } from 'react-i18next';
import { spring } from '../../components/motion';
import { definitionParent, shown, type KnowledgeSnapshot } from '../../lib/knowledge';
import { ConceptDefineButton } from '../source/ConceptDefine';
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
  // Those in the draft, not applied yet: drawn first, each in place of the one it redefines.
  const drafted = (draft?.changes ?? []).flatMap((c) => (c.kind === 'term.add' ? [c.term] : []));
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
      <DraftBar projectId={projectId} snapshot={snapshot} />
    </div>
  );
}
