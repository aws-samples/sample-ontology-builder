import { Layers, Sparkles } from 'lucide-react';
import './definition.css';
import { motion, type Variants } from 'motion/react';
import { useTranslation } from 'react-i18next';
import { spring } from '../../components/motion';
import { BOUND_KEY, useUnits } from './DefinitionWords';
import { termNamed } from './drafted-definitions';
import {
  shownLabel,
  tableTitle,
  type DefinitionCondition,
  type DefinitionDraft,
  type DefinitionStructure,
  type KnowledgeSnapshot,
  type RelationType,
  type TermKnowledge,
} from '../../lib/knowledge';

type Branch = {
  key: string;
  text: string;
  state: 'applied' | 'unknown' | 'uses' | 'meaning' | 'relation';
  /** Of a defined concept it is made of: that one's own branches, beneath it, however deep. */
  children?: Branch[];
};

const tree: Variants = { shown: { transition: { staggerChildren: 0.09, delayChildren: 0.04 } } };
const node: Variants = {
  hidden: { opacity: 0, y: 10, scale: 0.96 },
  shown: { opacity: 1, y: 0, scale: 1, transition: spring.gentle },
};
const link: Variants = {
  hidden: { opacity: 0, scaleY: 0 },
  shown: { opacity: 1, scaleY: 1, transition: spring.gentle },
};
const branch: Variants = {
  hidden: { opacity: 0, x: -12 },
  shown: { opacity: 1, x: 0, transition: spring.gentle },
};

/**
 * A concept's definition as a small picture: what it is a kind of, the concept itself,
 * and each condition beside it, said by its labels in the reader's language, marked by
 * whether a question applies it now, later, or no column says it yet. Drawn the same in
 * the dialog that drafts it and wherever the definition is read.
 */
export function DefinitionTree({
  name,
  structure,
  parent,
  snapshot,
  terms = [],
  relationTypes = [],
}: {
  name: string;
  structure: DefinitionStructure;
  parent?: DefinitionDraft['parent'];
  snapshot: KnowledgeSnapshot;
  /** Concepts defined beside it, not in the knowledge yet (in the same draft). */
  terms?: TermKnowledge[];
  /** Relations defined beside it, not in the knowledge yet. */
  relationTypes?: RelationType[];
}) {
  const { t } = useTranslation('knowledge');
  const units = useUnits();
  const table = (id?: string | null) => snapshot.tables.find((x) => x.id === id);
  const said = (c: DefinitionCondition) => {
    // Its label alone, in the reader's language: a picture a person reads at a glance.
    const found = table(c.table)?.columns.find((x) => x.name === c.column);
    const of = found ? shownLabel(found, c.column) : c.column;
    const values = Array.isArray(c.value) ? c.value : [c.value];
    const op = c.op.toLowerCase();
    if (op === 'in') return t('define.op.in', { column: of, values: values.join(', ') });
    if (op === 'not in') return t('define.op.notIn', { column: of, values: values.join(', ') });
    if (op === 'between') return `${of} ${values.join(' ~ ')}`;
    if (op === 'like') return t('define.op.like', { column: of, value: values[0] });
    if (op === 'is null') return t('define.op.isNull', { column: of });
    if (op === 'is not null') return t('define.op.isNotNull', { column: of });
    const sign: Record<string, string> = { '!=': '≠', '>=': '≥', '<=': '≤' };
    return `${of} ${sign[op] ?? op} ${values.join(', ')}`;
  };
  const known = [...terms, ...(snapshot.terms ?? [])];
  // A table the knowledge does not hold (none on a new project, one dropped since): its id.
  const tableSaid = (id: string) => {
    const found = table(id);
    return found ? tableTitle(found) : id;
  };
  // Its branches: conditions, rows required, the concepts it is made of (each unfolded into
  // its own, never into one met above it), and the words no column says.
  const branchesOf = (of: DefinitionStructure, at: string, seen: string[]): Branch[] => [
    ...of.conditions.map((c, i) => ({
      key: `${at}c${i}`,
      text: c.table === of.table ? said(c) : `${tableSaid(c.table)} · ${said(c)}`,
      state: 'applied' as const,
    })),
    ...of.related_rows.map((r, i) => {
      const where = r.conditions.map(said).join(', ');
      return {
        key: `${at}r${i}`,
        text: r.within_days
          ? t(r.absent ? 'define.related.noneWithin' : 'define.related.within', {
              table: tableSaid(r.table),
              days: r.within_days,
              where: where ? ` (${where})` : '',
            })
          : t(r.absent ? 'define.related.none' : 'define.related.any', {
              table: tableSaid(r.table),
              where: where ? ` (${where})` : '',
            }),
        state: 'applied' as const,
      };
    }),
    ...(of.uses ?? []).map((used, i) => {
      const term = termNamed(known, used);
      const key = `${at}d${i}`;
      const own =
        term?.structure && !seen.includes(used)
          ? branchesOf(term.structure, `${key}.`, [...seen, used])
          : [];
      return {
        key,
        text: term ? shownLabel({ label: term.term, i18n: term.i18n }, used) : used,
        state: 'uses' as const,
        // What it is: its own branches, else its meaning in words.
        children: own.length
          ? own
          : term
            ? [{ key: `${key}.m`, text: term.meaning, state: 'meaning' as const }]
            : [],
      };
    }),
    ...(of.relations ?? []).map((r, i) => {
      const kind = [...relationTypes, ...(snapshot.relation_types ?? [])].find(
        (x) => x.name === r.relation,
      );
      const target =
        r.target_kind === 'concept'
          ? shownLabel(snapshot.concepts?.find((c) => c.name === r.target) ?? {}, r.target)
          : r.target_kind === 'term'
            ? shownLabel({ label: r.target, i18n: termNamed(known, r.target)?.i18n }, r.target)
            : shownLabel(snapshot.individuals?.find((x) => x.name === r.target) ?? {}, r.target);
      const value =
        r.value != null
          ? ` ${t(`define.bound.${BOUND_KEY[r.op ?? '=']}Value`, {
              value: units.value(r.value, kind?.parameter?.unit),
            })}`
          : '';
      return {
        key: `${at}l${i}`,
        text: t('define.relates', {
          target,
          relation: kind ? shownLabel(kind, r.relation) : r.relation,
          value,
        }),
        state: 'relation' as const,
      };
    }),
    ...of.unmapped.map((u, i) => ({ key: `${at}u${i}`, text: u, state: 'unknown' as const })),
  ];
  const branches = branchesOf(structure, '', [name]);
  const parentLabel = !parent
    ? ''
    : parent.kind === 'concept'
      ? shownLabel(snapshot.concepts?.find((c) => c.name === parent.id) ?? {}, parent.label)
      : table(parent.id)
        ? tableTitle(table(parent.id)!)
        : parent.label;
  return (
    <motion.div
      className="definition-tree"
      initial="hidden"
      animate="shown"
      variants={tree}
      // A named group, so its name is read out (a bare div's aria-label is not).
      role="group"
      aria-label={t('define.treeLabel', { name })}
    >
      {parent && (
        <>
          <motion.div className="def-node def-parent" variants={node}>
            <Layers size={14} aria-hidden="true" />
            <span>{parentLabel}</span>
            <small>{t(`define.parent.${parent.kind}`)}</small>
          </motion.div>
          <motion.div className="def-kind-of" variants={link}>
            <span title={t('define.kindOf', { parent: parentLabel })}>
              {t('define.kindOf', { parent: parentLabel })}
            </span>
          </motion.div>
        </>
      )}
      <motion.div className="def-node def-self" variants={node}>
        <Sparkles size={14} aria-hidden="true" />
        <strong>{name || t('define.unnamed')}</strong>
      </motion.div>
      {!!structure.broader?.length && (
        <motion.p className="def-broader" variants={node}>
          {structure.broader.map((b) => (
            <span key={b}>{t('define.kindOf', { parent: b })}</span>
          ))}
        </motion.p>
      )}
      {branches.length > 0 && <Branches branches={branches} />}
    </motion.div>
  );
}

/** Branches beneath a node, each a concept it is made of unfolded beneath it in turn. */
function Branches({ branches, nested = false }: { branches: Branch[]; nested?: boolean }) {
  const { t } = useTranslation('knowledge');
  return (
    <motion.ul className={`def-branches${nested ? ' def-nested' : ''}`} variants={tree}>
      {branches.map((b) => (
        <motion.li key={b.key} data-state={b.state} variants={branch}>
          <span className="def-condition">{b.text}</span>
          {b.state !== 'meaning' && <em className="def-state">{t(`define.state.${b.state}`)}</em>}
          {!!b.children?.length && <Branches branches={b.children} nested />}
        </motion.li>
      ))}
    </motion.ul>
  );
}
