import { useQuery } from '@tanstack/react-query';
import { AlertTriangle, CheckCircle2, MinusCircle } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { Select } from '../../components/Select';
import { keys } from '../../lib/query-keys';
import {
  contextApi,
  type BindingStatus,
  type ContextBinding,
  type ContextReview,
  type ContextReviewInput,
} from '../../lib/source-context';

type Patch = Omit<ContextReviewInput, 'version'>;
const SKIPPED: BindingStatus[] = ['conflict', 'ambiguous', 'unavailable', 'exact', 'structural'];

const pathOf = (binding: ContextBinding) =>
  binding.claim.path
    .map((part) => part.replace(/^k:/, ''))
    .join('.')
    .replaceAll('.[]', '[]') || binding.collection.name;

const targetOf = (binding: ContextBinding) =>
  binding.targets.map((t) => `${t.table}${t.column ? `.${t.column}` : ''}`).join(', ');

function Citation({ binding }: { binding: ContextBinding }) {
  const { t } = useTranslation('sourceContext');
  const { citation } = binding.claim;
  return (
    <details className="context-citation">
      <summary>
        {t('evidence')}
        {citation.sheet && ` · ${citation.sheet} · ${citation.cell}`}
      </summary>
      <blockquote>{citation.quote}</blockquote>
    </details>
  );
}

/** Declarations of one column that contradict each other: the person keeps one. */
function Conflicts({
  projectId,
  view,
  disabled,
  save,
}: {
  projectId: string;
  view: ContextReview;
  disabled: boolean;
  save: (body: Patch) => void;
}) {
  const { t } = useTranslation('sourceContext');
  const { draft } = view;
  const names = new Map(draft.material_refs.map((m) => [m.document_id, m.name]));
  const found = useQuery({
    queryKey: keys.contextBindings(projectId, draft.id, draft.version, 'conflicting'),
    queryFn: async () => {
      // Collect the whole revision so alternatives split across pages stay together.
      const bindings: ContextBinding[] = [];
      let start: number | null = 0;
      while (start !== null) {
        const page = await contextApi.bindings(
          projectId,
          draft.id,
          draft.version,
          start,
          undefined,
          '',
          undefined,
          true,
        );
        bindings.push(...page.bindings);
        start = page.next ?? null;
      }
      return { bindings };
    },
    refetchOnWindowFocus: false,
  });
  const groups = new Map<string, ContextBinding[]>();
  for (const binding of found.data?.bindings ?? []) {
    const key = [binding.id, ...(binding.conflicts ?? [])].sort().join(' ');
    groups.set(key, [...(groups.get(key) ?? []), binding]);
  }
  return (
    <section className="context-group" data-tone="warning" aria-labelledby="context-conflicts">
      <header>
        <AlertTriangle size={16} aria-hidden="true" />
        <h3 id="context-conflicts">{t('fieldGroups.choose')}</h3>
        <span className="context-count">{view.open_conflicts}</span>
      </header>
      <p className="field-hint">{t('fieldGroups.chooseHint')}</p>
      {found.isPending && <p role="status">{t('loading')}</p>}
      {found.isError && (
        <p className="form-error" role="alert">
          {found.error.message}
        </p>
      )}
      <ul className="context-cards">
        {[...groups.values()].map((members) => (
          <li className="context-card" key={members[0].id}>
            <div className="context-card-head">
              <code className="context-path">{pathOf(members[0])}</code>
              <small className="context-target">{targetOf(members[0])}</small>
            </div>
            <div
              className="context-options context-options-stacked"
              role="group"
              aria-label={pathOf(members[0])}
            >
              {members.map((binding) => (
                <div className="context-option-block" key={binding.id}>
                  <button
                    type="button"
                    className="context-option"
                    disabled={disabled}
                    onClick={() => save({ resolved: [binding.id] })}
                  >
                    <span className="context-option-name">{binding.claim.description}</span>
                    <span className="context-evidence">
                      {t('from', { name: names.get(binding.material) ?? binding.material })}
                    </span>
                  </button>
                  <Citation binding={binding} />
                </div>
              ))}
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}

/** Applied or not, a page at a time, read only once the person opens it. */
function FieldList({
  projectId,
  view,
  accepted,
  disabled,
  save,
}: {
  projectId: string;
  view: ContextReview;
  accepted: boolean;
  disabled: boolean;
  save: (body: Patch) => void;
}) {
  const { t } = useTranslation('sourceContext');
  const [status, setStatus] = useState<BindingStatus>();
  const [search, setSearch] = useState('');
  const [start, setStart] = useState(0);
  const { draft } = view;
  const fields = useQuery({
    queryKey: keys.contextBindings(
      projectId,
      draft.id,
      draft.version,
      start,
      status,
      search,
      accepted,
    ),
    queryFn: () =>
      contextApi.bindings(projectId, draft.id, draft.version, start, status, search, accepted),
    refetchOnWindowFocus: false,
  });
  return (
    <div className="context-fields">
      <div className="context-toolbar">
        <input
          type="search"
          value={search}
          aria-label={t('fieldSearch')}
          placeholder={t('fieldSearch')}
          onChange={(event) => {
            setSearch(event.target.value);
            setStart(0);
          }}
        />
        {!accepted && (
          <Select
            aria-label={t('statusFilter')}
            value={status ?? ''}
            onChange={(event) => {
              setStatus((event.target.value || undefined) as BindingStatus | undefined);
              setStart(0);
            }}
          >
            <option value="">{t('all')}</option>
            {SKIPPED.map((state) => (
              <option value={state} key={state}>
                {t(`binding.${state}`)}
              </option>
            ))}
          </Select>
        )}
      </div>
      <ul className="context-lines context-field-lines">
        {fields.data?.bindings.map((binding) => {
          const selectable = ['exact', 'structural'].includes(binding.status);
          return (
            <li
              className="context-line context-field"
              key={binding.id}
              data-status={binding.status}
            >
              <label className="context-field-name">
                <input
                  type="checkbox"
                  aria-label={`${binding.claim.description || pathOf(binding)} · ${t('selectDescription')}`}
                  checked={binding.accepted ?? false}
                  disabled={disabled || !selectable}
                  onChange={(event) =>
                    save(
                      event.target.checked
                        ? { accept_add: [binding.id] }
                        : { accept_remove: [binding.id] },
                    )
                  }
                />
                <code className="context-path">{pathOf(binding)}</code>
              </label>
              <span className="context-field-text">
                {binding.claim.description}
                <span className="context-field-sub">
                  <small className="context-target" title={targetOf(binding)}>
                    {targetOf(binding) || binding.collection.name}
                  </small>
                  <Citation binding={binding} />
                </span>
              </span>
              <span className="context-line-meta">
                {!accepted && (
                  <span
                    className="context-chip"
                    data-tone={selectable ? 'info' : undefined}
                    title={binding.reason || undefined}
                  >
                    {selectable ? t('leftOut') : t(`binding.${binding.status}`)}
                  </span>
                )}
              </span>
            </li>
          );
        })}
      </ul>
      {fields.isPending && <p role="status">{t('loading')}</p>}
      {fields.isError && (
        <p className="form-error" role="alert">
          {fields.error.message}
        </p>
      )}
      {fields.data?.total === 0 && <p className="field-hint">{t('noBindings')}</p>}
      {!!fields.data?.total && fields.data.total > fields.data.bindings.length && (
        <div className="context-pager">
          <Button
            variant="ghost"
            disabled={!start || fields.isFetching}
            onClick={() => setStart(Math.max(0, start - 100))}
          >
            {t('previous')}
          </Button>
          <span>
            {t('page', {
              start: start + 1,
              end: start + fields.data.bindings.length,
              total: fields.data.total,
            })}
          </span>
          <Button
            variant="ghost"
            disabled={fields.data.next == null || fields.isFetching}
            onClick={() => setStart(fields.data!.next!)}
          >
            {t('next')}
          </Button>
        </div>
      )}
    </div>
  );
}

/** The fields tab: exact descriptions applied by themselves and folded away, the columns
 * documents describe differently open, and what cannot apply said with why. */
export function ContextFields({
  projectId,
  view,
  disabled,
  save,
}: {
  projectId: string;
  view: ContextReview;
  disabled: boolean;
  save: (body: Patch) => void;
}) {
  const { t } = useTranslation('sourceContext');
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const total = Object.values(view.counts).reduce((sum, n) => sum + n, 0);
  const skipped = Math.max(0, total - view.accepted);
  if (!total) return <p className="field-hint">{t('noBindings')}</p>;
  const fold = (key: 'applied' | 'skipped') => ({
    open: !!open[key],
    onToggle: (event: React.SyntheticEvent<HTMLDetailsElement>) => {
      const shown = event.currentTarget.open;
      setOpen((now) => ({ ...now, [key]: shown }));
    },
  });
  return (
    <div className="context-fields-tab">
      {view.open_conflicts > 0 && (
        <Conflicts projectId={projectId} view={view} disabled={disabled} save={save} />
      )}
      <details className="context-group" data-tone="success" {...fold('applied')}>
        <summary>
          <CheckCircle2 size={16} aria-hidden="true" />
          <span className="context-group-title">{t('fieldGroups.applied')}</span>
          <span className="context-count">{view.accepted}</span>
        </summary>
        <p className="field-hint">{t('fieldGroups.appliedHint')}</p>
        {open.applied && (
          <FieldList projectId={projectId} view={view} accepted disabled={disabled} save={save} />
        )}
      </details>
      {!!skipped && (
        <details className="context-group" data-tone="muted" {...fold('skipped')}>
          <summary>
            <MinusCircle size={16} aria-hidden="true" />
            <span className="context-group-title">{t('fieldGroups.skipped')}</span>
            <span className="context-count">{skipped}</span>
          </summary>
          <p className="field-hint">{t('fieldGroups.skippedHint')}</p>
          {open.skipped && (
            <FieldList
              projectId={projectId}
              view={view}
              accepted={false}
              disabled={disabled}
              save={save}
            />
          )}
        </details>
      )}
    </div>
  );
}
