import { Layers, Sparkles } from 'lucide-react';
import './definition.css';
import { motion, type Variants } from 'motion/react';
import { useTranslation } from 'react-i18next';
import { spring } from '../../components/motion';
import {
  APPLIED_OPS,
  shownLabel,
  tableTitle,
  type DefinitionCondition,
  type DefinitionDraft,
  type DefinitionStructure,
  type KnowledgeSnapshot,
} from '../../lib/knowledge';

type Branch = {
  key: string;
  text: string;
  state: 'applied' | 'later' | 'unknown' | 'uses';
  /** Of a defined concept it is made of: that one's own conditions, beneath it. */
  inner?: string[];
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
}: {
  name: string;
  structure: DefinitionStructure;
  parent?: DefinitionDraft['parent'];
  snapshot: KnowledgeSnapshot;
}) {
  const { t } = useTranslation('knowledge');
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
  const branches: Branch[] = [
    ...structure.conditions.map((c, i) => ({
      key: `c${i}`,
      text: c.table === structure.table ? said(c) : `${tableTitle(table(c.table)!)} · ${said(c)}`,
      state: (APPLIED_OPS.has(c.op.toLowerCase()) && c.table === structure.table
        ? 'applied'
        : 'later') as Branch['state'],
    })),
    ...structure.related_rows.map((r, i) => {
      const of = table(r.table);
      const where = r.conditions.map(said).join(', ');
      return {
        key: `r${i}`,
        text: r.within_days
          ? t(r.absent ? 'define.related.noneWithin' : 'define.related.within', {
              table: of ? tableTitle(of) : r.table,
              days: r.within_days,
              where: where ? ` (${where})` : '',
            })
          : t(r.absent ? 'define.related.none' : 'define.related.any', {
              table: of ? tableTitle(of) : r.table,
              where: where ? ` (${where})` : '',
            }),
        state: 'later' as const,
      };
    }),
    ...(structure.uses ?? []).map((used, i) => {
      const term = snapshot.terms?.find((x) => x.term === used);
      return {
        key: `d${i}`,
        text: term ? shownLabel({ label: term.term, i18n: term.i18n }, used) : used,
        state: 'uses' as const,
        inner: term?.structure?.conditions.map(said) ?? (term ? [term.meaning] : []),
      };
    }),
    ...structure.unmapped.map((u, i) => ({ key: `u${i}`, text: u, state: 'unknown' as const })),
  ];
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
            <span>{t('define.kindOf', { parent: parentLabel })}</span>
          </motion.div>
        </>
      )}
      <motion.div className="def-node def-self" variants={node}>
        <Sparkles size={14} aria-hidden="true" />
        <strong>{name || t('define.unnamed')}</strong>
      </motion.div>
      {branches.length > 0 && (
        <motion.ul className="def-branches" variants={tree}>
          {branches.map((b) => (
            <motion.li key={b.key} data-state={b.state} variants={branch}>
              <span className="def-condition">{b.text}</span>
              <em className="def-state">{t(`define.state.${b.state}`)}</em>
              {!!b.inner?.length && (
                <ul className="def-inner">
                  {b.inner.map((said) => (
                    <li key={said}>{said}</li>
                  ))}
                </ul>
              )}
            </motion.li>
          ))}
        </motion.ul>
      )}
    </motion.div>
  );
}
