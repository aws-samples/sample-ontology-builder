import { CalendarRange, Hash, KeyRound, Search, Tag, Type } from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import { useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Dialog } from '../../components/Dialog';
import { locale } from '../../i18n';
import { formWords, shown } from '../../lib/knowledge';
import type {
  CodeDomain,
  ColumnKnowledge,
  KnowledgeSnapshot,
  TableKnowledge,
} from '../../lib/knowledge';
import type { Table } from '../../lib/sources';

const ROLE_ICON: Record<ColumnKnowledge['role'], LucideIcon> = {
  identifier: KeyRound,
  time: CalendarRange,
  measure: Hash,
  code: Tag,
  dimension: Tag,
  attribute: Type,
  other: Type,
};

/** The groups a table's columns are shown in, in this order: what each is for in a question. */
const GROUPS = ['identifier', 'category', 'measure', 'time', 'other'] as const;
type Group = (typeof GROUPS)[number];
const GROUP_OF: Record<ColumnKnowledge['role'], Group> = {
  identifier: 'identifier',
  code: 'category',
  dimension: 'category',
  measure: 'measure',
  time: 'time',
  attribute: 'other',
  other: 'other',
};

type Column = { name: string; type: string; about?: ColumnKnowledge; partition: boolean };

/** Every column of a table, the catalog's with what the knowledge made of each. */
export function tableColumns(table: Table, known?: TableKnowledge): Column[] {
  return [
    ...table.columns.map((c) => ({ ...c, partition: false })),
    ...table.partition_keys.map((c) => ({ ...c, partition: true })),
  ].map((c) => ({ ...c, about: known?.columns.find((k) => k.name === c.name) }));
}

/**
 * A table's columns grouped by what each is (identifiers, groupings, measures, times,
 * the rest), each group saying how many, found by what one types. A table the analysis
 * has not read has no groups: its columns are the catalog's, in its order.
 */
export function TableColumns({
  table,
  known,
  snapshot,
}: {
  table: Table;
  known?: TableKnowledge;
  snapshot: KnowledgeSnapshot | undefined;
}) {
  const { t } = useTranslation('sources');
  const id = useId();
  const [find, setFind] = useState('');
  const columns = tableColumns(table, known);
  const words = find.trim().toLocaleLowerCase(locale());
  const matches = words
    ? columns.filter(({ name, about }) =>
        [name, about?.label, about?.description, ...(about ? formWords(about) : [])].some((text) =>
          text?.toLocaleLowerCase(locale()).includes(words),
        ),
      )
    : columns;
  const groups = known
    ? GROUPS.map((group) => ({
        group,
        list: matches.filter((c) => GROUP_OF[c.about?.role ?? 'other'] === group),
      })).filter((g) => g.list.length)
    : [{ group: null, list: matches }];
  const row = (column: Column) => (
    <ColumnRow
      key={column.name}
      column={column}
      domain={
        column.about &&
        snapshot?.code_domains?.find(
          (d) => d.table === known?.id && d.code_column === column.about!.name,
        )
      }
    />
  );
  return (
    <div className="explorer-columns-panel">
      {columns.length > 8 && (
        <div className="source-search explorer-columns-find">
          <Search size={15} aria-hidden="true" />
          <input
            type="search"
            aria-label={t('explore.columnsFind')}
            placeholder={t('explore.columnsFind')}
            value={find}
            onChange={(event) => setFind(event.target.value)}
          />
        </div>
      )}
      {matches.length === 0 && <p className="field-hint">{t('explore.noColumnMatch')}</p>}
      {groups.map(({ group, list }) =>
        group ? (
          <section key={group} className="explorer-column-group" data-group={group}>
            <h5 id={`${id}-${group}`}>
              {t(`explore.group.${group}`)} <span>{list.length}</span>
            </h5>
            <ul className="explorer-columns" aria-labelledby={`${id}-${group}`}>
              {list.map(row)}
            </ul>
          </section>
        ) : (
          <ul key="all" className="explorer-columns" aria-label={t('explore.tab.columns')}>
            {list.map(row)}
          </ul>
        ),
      )}
    </div>
  );
}

function ColumnRow({ column, domain }: { column: Column; domain?: CodeDomain }) {
  const { t } = useTranslation('sources');
  const { name, type, about, partition } = column;
  const Icon = ROLE_ICON[about?.role ?? 'other'];
  const words = shown(about ?? {});
  const label = words.label || name;
  return (
    <li data-role={about?.role}>
      <span
        className="explorer-role"
        title={about ? t(`explore.role.${about.role}`) : undefined}
        aria-hidden="true"
      >
        <Icon size={12} />
      </span>
      <span className="explorer-column">
        <strong title={words.description || undefined}>{label}</strong>
        <small>
          {label !== name && (
            <>
              <code>{name}</code> ·{' '}
            </>
          )}
          <code>{type}</code>
          {partition && ` · ${t('detail.partition')}`}
          {/* Said where its group holds more than one kind (a code or a grouping, …). */}
          {about &&
            ['category', 'other'].includes(GROUP_OF[about.role]) &&
            ` · ${t(`explore.role.${about.role}`)}`}
        </small>
        {about?.excludes_rows_when && (
          <em className="explorer-rule">
            {t('explore.excluded', { value: about.excludes_rows_when })}
          </em>
        )}
      </span>
      {about && <ColumnValues column={about} label={label} domain={domain} />}
    </li>
  );
}

/**
 * The values a column holds, as the analysis saw them, and what each code means when the
 * knowledge has a code list for it: behind a button that says how many, in a window of
 * their own (there may be very many), found by what one types.
 */
function ColumnValues({
  column,
  label,
  domain,
}: {
  column: ColumnKnowledge;
  label: string;
  domain?: CodeDomain;
}) {
  const { t } = useTranslation('sources');
  const [open, setOpen] = useState(false);
  const [find, setFind] = useState('');
  const pairs: [string, string | undefined][] = domain
    ? Object.entries(domain.values)
    : column.values.map((v) => [v, undefined]);
  if (!pairs.length) return null;
  const words = find.trim().toLocaleLowerCase(locale());
  const shown = pairs.filter(([code, label]) =>
    `${code} ${label ?? ''}`.toLocaleLowerCase(locale()).includes(words),
  );
  return (
    <>
      <button
        type="button"
        className="explorer-values-open"
        aria-haspopup="dialog"
        aria-label={t('explore.valuesOf', { column: label, count: pairs.length })}
        onClick={() => setOpen(true)}
      >
        {t('explore.values', { count: pairs.length })}
      </button>
      <Dialog
        open={open}
        title={t('explore.valuesTitle', { column: label })}
        onClose={() => setOpen(false)}
        className="explorer-values-dialog"
      >
        <div className="explorer-values-body">
          <p className="explorer-values-about">
            <span>{domain ? t('explore.valuesDomain') : t('explore.valuesSeen')}</span>
            <strong>{t('explore.values', { count: pairs.length })}</strong>
          </p>
          {pairs.length > 12 && (
            <div className="source-search">
              <Search size={16} aria-hidden="true" />
              <input
                type="search"
                aria-label={t('explore.valuesFind')}
                placeholder={t('explore.valuesFind')}
                value={find}
                onChange={(event) => setFind(event.target.value)}
              />
            </div>
          )}
          {domain ? (
            // A code list reads as a dictionary: each code, then what it means.
            <ol
              className="explorer-codes"
              aria-label={label}
              style={{
                ['--code' as string]: `${Math.min(18, Math.max(4, ...shown.map(([c]) => c.length)))}ch`,
              }}
            >
              {shown.map(([code, label], i) => (
                <li key={code} style={{ ['--i' as string]: i }}>
                  <code>{code}</code>
                  <span className="explorer-code-line" aria-hidden="true" />
                  <span className="explorer-code-meaning">{label}</span>
                </li>
              ))}
            </ol>
          ) : (
            <ul className="explorer-seen" aria-label={label}>
              {shown.map(([code], i) => (
                <li key={code} style={{ ['--i' as string]: i }}>
                  {code}
                </li>
              ))}
            </ul>
          )}
          {shown.length === 0 && <p className="field-hint">{t('detail.noMatch')}</p>}
        </div>
      </Dialog>
    </>
  );
}
