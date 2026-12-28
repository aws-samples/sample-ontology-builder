import { keys } from '../../lib/query-keys';
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type ComponentProps,
  type ReactNode,
} from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import {
  ArrowUpRight,
  ChevronLeft,
  ChevronRight,
  ChevronsLeft,
  CircleCheck,
  ClipboardCheck,
  Search,
  Info,
  SlidersHorizontal,
} from 'lucide-react';
import { Dialog } from '../../components/Dialog';
import { Button } from '../../components/Button';
import { LoadError } from '../../components/LoadError';
import { DecisionInboxSkeleton } from './DecisionInboxSkeleton';
import { request } from '../../lib/api';
import { isAccessError } from '../../lib/query-access';
import { useProjectAccessEpoch } from '../../lib/useRealtime';
import {
  knowledgeApi,
  describeMetric,
  proposalChoices,
  proposalKey,
  proposalsOf,
  shownLabel,
  tableTitle,
  type Change,
  type ChangeSet,
  type KnowledgeSnapshot,
} from '../../lib/knowledge';
import './decision-inbox.css';
import { DecisionGroup, individualDecision } from './DecisionGroup';
import { DecisionConsequence } from './DecisionConsequence';
import { ChangeSides } from './ChangeSides';

import { decisionDisplay, type Decision } from '../../lib/decision-display';
import { pickKept } from '../../lib/display-text';
import { PreparingMark } from '../../components/PreparingMark';

export function DecisionInbox(props: ComponentProps<typeof DecisionInboxSession>) {
  const epoch = useProjectAccessEpoch(props.projectId);
  return <DecisionInboxSession key={`${props.projectId}:${epoch}`} {...props} />;
}

function DecisionFrame({
  embedded,
  onClose,
  children,
}: {
  embedded: boolean;
  onClose: () => void;
  children: ReactNode;
}) {
  const { t } = useTranslation('review');
  return embedded ? (
    <div className="decision-embedded">{children}</div>
  ) : (
    <Dialog open title={t('worklist.title')} onClose={onClose} className="decision-inbox-dialog">
      {children}
    </Dialog>
  );
}

const isPair = (decision: Decision) => decision.id.startsWith('definition_pair:');

/** The changes a decision would take: its own, its waiting set's, or its proposal's. */
function decisionChanges(
  decision: Decision,
  snapshot: KnowledgeSnapshot | undefined,
  waiting: ChangeSet[],
): Change[] {
  if (decision.changes?.length) return decision.changes;
  if (decision.kind === 'pending')
    return waiting.find((set) => `change:${set.id}` === decision.id)?.changes ?? [];
  if (decision.kind !== 'proposals' || !snapshot) return [];
  // Which of two definitions is the project's has no old and new side: both are shown.
  const proposal = proposalsOf(snapshot.tables, snapshot.metrics).find((found) =>
    [decision.id, ...(decision.aliases ?? [])].includes(proposalKey(found)),
  );
  return proposal ? [proposalChoices(proposal).accept] : [];
}

function DecisionInboxSession({
  projectId,
  onClose,
  onOpen,
  target = '',
  canEdit = true,
  snapshot,
  changes = [],
  embedded = false,
}: {
  projectId: string;
  onClose: () => void;
  onOpen: (kind: string, id: string) => void;
  target?: string;
  canEdit?: boolean;
  snapshot?: KnowledgeSnapshot;
  /** The project's prepared changes: what a waiting one would write is read from them. */
  changes?: ChangeSet[];
  embedded?: boolean;
}) {
  const { t } = useTranslation('review');
  const client = useQueryClient();
  const [offset, setOffset] = useState(0);
  const [searchInput, setSearchInput] = useState('');
  const [search, setSearch] = useState('');
  const [reviewState, setReviewState] = useState<'now' | 'in_flow' | 'quiet' | 'deferred' | 'all'>(
    'now',
  );
  const listElement = useRef<HTMLElement>(null);
  const [filterTarget, setFilterTarget] = useState(target);
  const [selected, setSelected] = useState<Decision | null>(null);
  const [selectionScope, setSelectionScope] = useState('');
  const [managing, setManaging] = useState(false);
  const [reason, setReason] = useState('');
  const [assignee, setAssignee] = useState('');
  const [groupAccessError, setGroupAccessError] = useState<Error | null>(null);
  useEffect(() => {
    if (searchInput.trim() === search) return;
    const timer = window.setTimeout(() => {
      setSearch(searchInput.trim());
      setOffset(0);
    }, 300);
    return () => window.clearTimeout(timer);
  }, [searchInput, search]);
  const pageScope = `${filterTarget}|${reviewState}|${search}`;
  const list = useQuery({
    queryKey: keys.decisions(projectId, 'all', offset, filterTarget, reviewState, search),
    queryFn: async ({ signal }) => {
      const page = await request<{
        items: Decision[];
        total: number;
        next: number | null;
        budget_exceeded: boolean;
        grouped?: boolean;
        decision_total?: number;
        counts?: Partial<
          Record<'all' | 'open' | 'blocked' | 'deferred' | 'now' | 'in_flow' | 'quiet', number>
        >;
        sections_by_origin?: Record<string, Record<'now' | 'in_flow' | 'quiet', number>>;
      }>(
        `/projects/${encodeURIComponent(projectId)}/knowledge/decisions?limit=20&offset=${offset}&include_deferred=true&target=${encodeURIComponent(filterTarget)}&grouped=${!filterTarget}&review_state=${filterTarget ? 'all' : reviewState}&search=${encodeURIComponent(search)}`,
        { signal },
      );
      return {
        ...page,
        pageOffset: offset,
        pageScope,
        viewState: filterTarget ? 'all' : reviewState,
        viewSearch: search,
      };
    },
    retry: false,
    staleTime: 15_000,
    placeholderData: (previous) => previous,
  });
  const inaccessible = isAccessError(list.error);
  const data = inaccessible ? undefined : list.data;
  const displayedScope = data?.pageScope ?? pageScope;
  const visibleSelected = managing || selectionScope === displayedScope ? selected : null;
  const changingView = Boolean(
    data && (data.pageScope !== pageScope || data.pageOffset !== offset),
  );
  const counts = inaccessible ? undefined : list.data?.counts;
  const byOrigin = inaccessible ? undefined : list.data?.sections_by_origin;
  const pageOffset = data?.pageOffset ?? 0;
  useLayoutEffect(() => {
    if (listElement.current) listElement.current.scrollTop = 0;
  }, [pageOffset, displayedScope]);
  // Expanded groups refresh their selected member from the member query, not its
  // older representative in the overview response.
  const refreshed = data?.items.find(
    (item) => item.id === visibleSelected?.id && (item.group?.count ?? 1) <= 1,
  );
  const remembered =
    refreshed &&
    visibleSelected &&
    (refreshed.basis !== visibleSelected.basis ||
      refreshed.state_revision >= visibleSelected.state_revision)
      ? refreshed
      : visibleSelected;
  const currentItem = inaccessible
    ? null
    : ((managing ? selected : remembered) ?? data?.items[0] ?? null);
  const current = currentItem ? individualDecision(currentItem) : null;
  const refreshSelection = useCallback(
    (items: Decision[]) => {
      if (managing) return;
      setSelected((previous) => {
        const next = items.find((item) => item.id === previous?.id);
        return next &&
          previous &&
          (next.basis !== previous.basis || next.state_revision >= previous.state_revision)
          ? next
          : previous;
      });
    },
    [managing],
  );
  const save = useMutation({
    mutationFn: async (state: 'open' | 'deferred') => {
      const decision = selected!;
      const body = {
        id: decision.id,
        basis: decision.basis,
        revision: decision.state_revision,
        state,
        reason,
        assignee,
      };
      await request(`/projects/${encodeURIComponent(projectId)}/knowledge/decisions/state`, {
        method: 'PUT',
        body: JSON.stringify(body),
      });
      return {
        ...decision,
        state,
        state_revision: decision.state_revision + 1,
        assignee: body.assignee,
        defer_reason: body.reason,
      };
    },
    onSuccess: async (saved) => {
      setSelected((item) => (item?.id === saved.id ? saved : item));
      setManaging(false);
      await client.invalidateQueries({ queryKey: keys.decisions(projectId) });
      await client.invalidateQueries({ queryKey: keys.decisionStates(projectId) });
    },
  });
  const prepare = useMutation({
    mutationFn: (decision: Decision) =>
      knowledgeApi.propose(projectId, {
        title: decision.title,
        changes: decision.changes!,
        apply: false,
      }),
    onSuccess: () => {
      onClose();
      onOpen('pending', '');
    },
  });
  const presentation = (decision: Decision) => {
    const shown = decisionDisplay(decision, snapshot);
    const pair = isPair(decision);
    const members =
      decision.group?.count && decision.group.count > 1
        ? decision.group.members.flatMap(
            (id) => snapshot?.metrics.find((metric) => metric.id === id) ?? [],
          )
        : shown.metrics;
    const names = [...new Set(members.map((metric) => shownLabel(metric, metric.name)))];
    const scopeTable =
      decision.group?.kind === 'calculations'
        ? snapshot?.tables.find((table) => table.id === decision.group?.members[0])
        : undefined;
    const groupSubject =
      (scopeTable ? tableTitle(scopeTable) : names.slice(0, 3).join(' · ')) +
      (names.length > 3 && !scopeTable
        ? t('worklist.moreMetrics', { count: names.length - 3 })
        : '');
    return {
      ...shown,
      title:
        decision.group && decision.group.count > 1 && groupSubject ? groupSubject : shown.title,
      subject:
        decision.group?.kind === 'unchanged' && decision.group.count > 1
          ? t('worklist.unchangedGroup', { count: decision.group.count })
          : decision.group && decision.group.count > 1 && scopeTable
            ? groupSubject
            : pair && names.length
              ? decision.group && decision.group.count > 1
                ? groupSubject
                : names.join(' · ')
              : shown.title,
      category:
        decision.group?.kind === 'calculations'
          ? t('worklist.calculationChanges')
          : pair
            ? t('decisionText.pairTitle')
            : decision.definitions
              ? t('worklist.definition')
              : decision.kind === 'pending'
                ? t('worklist.change')
                : t('worklist.check'),
    };
  };
  const display = current ? presentation(current) : null;
  const selectDecision = (decision: Decision) => {
    setSelected(individualDecision(decision));
    setSelectionScope(displayedScope);
    setManaging(false);
    save.reset();
  };
  const index = data?.items.findIndex((item) => item.id === current?.id) ?? -1;
  const range = data
    ? t(data.grouped ? 'worklist.groupRange' : 'worklist.pageRange', {
        start: data.items.length ? pageOffset + 1 : 0,
        end: pageOffset + data.items.length,
        total: data.total,
      })
    : '';
  const accessError = [list.error, save.error, prepare.error, groupAccessError].find(isAccessError);
  if (accessError)
    return (
      <DecisionFrame embedded={embedded} onClose={onClose}>
        <LoadError
          error={accessError}
          onRetry={() => {
            void list.refetch().then((result) => {
              if (result.isSuccess) {
                if (groupAccessError) {
                  client.removeQueries({ queryKey: keys.decisions(projectId, 'group-members') });
                  setSelected(null);
                  setManaging(false);
                  setGroupAccessError(null);
                }
                save.reset();
                prepare.reset();
              }
            });
          }}
        />
      </DecisionFrame>
    );
  return (
    <DecisionFrame embedded={embedded} onClose={onClose}>
      <div className="decision-inbox">
        <div className="decision-inbox-heading">
          {data ? (
            <span className="decision-total">
              <ClipboardCheck size={16} aria-hidden="true" />
              {data.grouped
                ? t('worklist.groupCount', {
                    groups: data.total,
                    count: data.decision_total ?? data.total,
                  })
                : t('worklist.count', { count: data.total })}
            </span>
          ) : (
            <span
              className="decision-skeleton-line decision-total-placeholder"
              aria-hidden="true"
            />
          )}
          {filterTarget && (
            <Button
              variant="secondary"
              onClick={() => {
                setFilterTarget('');
                setOffset(0);
              }}
            >
              {t('worklist.showAll')}
            </Button>
          )}
        </div>
        {!filterTarget && (
          <div
            className="decision-inbox-filters"
            role="group"
            aria-label={t('worklist.filterLabel')}
          >
            {(['now', 'in_flow', 'quiet', 'deferred', 'all'] as const).map((state) => (
              <button
                key={state}
                type="button"
                aria-pressed={reviewState === state}
                disabled={!counts || managing || save.isPending}
                onClick={() => {
                  setReviewState(state);
                  setOffset(0);
                }}
              >
                {t(`worklist.filters.${state}`)} <span>{counts?.[state] ?? '-'}</span>
              </button>
            ))}
          </div>
        )}
        {!filterTarget && byOrigin && Object.keys(byOrigin).length > 0 && (
          <ul className="decision-inbox-origins" aria-label={t('worklist.sectionsLabel')}>
            {(['document', 'analysis', 'person'] as const)
              .filter((origin) => byOrigin[origin])
              .map((origin) => (
                <li key={origin}>
                  <strong>{t(`worklist.origins.${origin}`)}</strong>{' '}
                  {t('worklist.sectionsSummary', byOrigin[origin])}
                </li>
              ))}
          </ul>
        )}
        {!filterTarget && (
          <label className="decision-inbox-search">
            <Search size={15} aria-hidden="true" />
            <input
              type="search"
              maxLength={200}
              value={searchInput}
              disabled={managing || save.isPending}
              aria-label={t('worklist.search')}
              placeholder={t('worklist.search')}
              onChange={(event) => setSearchInput(event.target.value)}
            />
          </label>
        )}

        {list.isError && <LoadError error={list.error} onRetry={() => void list.refetch()} />}
        {filterTarget && (
          <div className="decision-inbox-notice">
            <Info size={15} aria-hidden="true" />
            <p>{t('worklist.budget')}</p>
          </div>
        )}
        {!data && !list.isError && <DecisionInboxSkeleton />}
        {data?.items.length === 0 && !current && (
          <p>
            {t(
              search
                ? 'worklist.noMatches'
                : reviewState === 'in_flow'
                  ? 'worklist.noInFlow'
                  : reviewState === 'quiet'
                    ? 'worklist.noQuiet'
                    : 'worklist.empty',
            )}
          </p>
        )}
        {(current || Boolean(data?.items.length)) && (
          <div className="decision-inbox-workspace">
            <div className="decision-inbox-sidebar">
              <div className="decision-list-heading">
                <strong>{t(data?.grouped ? 'worklist.groups' : 'worklist.list')}</strong>
                <span>{range}</span>
                <span className="decision-update-status" role="status" aria-live="polite">
                  {list.isFetching && (
                    <>
                      <i className="decision-update-dot" aria-hidden="true" />
                      {changingView ? (
                        t('worklist.updatingList')
                      ) : (
                        <span className="visually-hidden">{t('worklist.updatingList')}</span>
                      )}
                    </>
                  )}
                </span>
              </div>
              <nav
                ref={listElement}
                className="decision-inbox-list"
                aria-label={t('worklist.list')}
                tabIndex={0}
                aria-busy={list.isFetching || undefined}
              >
                {data?.items.some((item) => (item.group?.count ?? 1) > 1) && (
                  <p className="decision-list-guide">{t('worklist.groupGuide')}</p>
                )}
                <ul>
                  {data?.items.map((decision, row) => {
                    const item = presentation(decision);
                    if (decision.group && decision.group.count > 1)
                      return (
                        <DecisionGroup
                          key={`${displayedScope}:${decision.group.id}`}
                          projectId={projectId}
                          decision={decision}
                          title={item.subject}
                          category={item.category}
                          selectedId={current?.id}
                          reviewState={data?.viewState ?? reviewState}
                          search={data?.viewSearch ?? search}
                          initialExpanded={row === 0}
                          receivedAt={list.dataUpdatedAt}
                          disabled={save.isPending || prepare.isPending || managing}
                          present={presentation}
                          onSelect={selectDecision}
                          onRefresh={refreshSelection}
                          onAccessError={setGroupAccessError}
                        />
                      );
                    return (
                      <li key={decision.id}>
                        <button
                          type="button"
                          disabled={save.isPending || prepare.isPending}
                          aria-label={`${item.title} · ${t(`worklist.${decision.state}`)}${decision.assignee ? ` · ${decision.assignee}` : ''}`}
                          aria-current={current?.id === decision.id ? 'true' : undefined}
                          title={item.title}
                          onClick={() => selectDecision(decision)}
                        >
                          <span className="decision-row-number" aria-hidden="true">
                            {String(pageOffset + row + 1).padStart(2, '0')}
                          </span>
                          <span className="decision-row-copy">
                            <span className="decision-row-category" aria-hidden="true">
                              {item.category}
                            </span>
                            <strong>{item.subject}</strong>
                            <small>
                              <span className="decision-state-dot" data-state={decision.state} />
                              {t(`worklist.${decision.state}`)}
                              {decision.assignee ? ` · ${decision.assignee}` : ''}
                            </small>
                          </span>
                          <ChevronRight size={14} aria-hidden="true" />
                        </button>
                      </li>
                    );
                  })}
                </ul>
              </nav>
            </div>
            {current && display && (
              <article
                key={current.id}
                className="decision-inbox-detail"
                aria-label={t('worklist.selected')}
              >
                <div className="decision-inbox-detail-scroll">
                  <header className="decision-detail-heading">
                    <div className="decision-detail-meta">
                      <span>
                        {index >= 0
                          ? t('worklist.decisionNumber', { number: pageOffset + index + 1 })
                          : t('worklist.selected')}
                      </span>
                      <span className="decision-state" data-state={current.state}>
                        <span className="decision-state-dot" data-state={current.state} />
                        {t(`worklist.${current.state}`)}
                      </span>
                    </div>
                    <span className="decision-detail-category">{display.category}</span>
                    <h3 aria-label={display.title}>{display.subject}</h3>
                  </header>
                  {snapshot && (
                    <ChangeSides
                      changes={decisionChanges(current, snapshot, changes)}
                      snapshot={snapshot}
                    />
                  )}
                  <section className="decision-reason">
                    <span className="decision-section-label">{t('worklist.reviewReason')}</span>
                    <p>{display.reason}</p>
                  </section>
                  <section className="decision-inbox-impact">
                    {current.impact === 'unknown' ? (
                      <Info size={16} aria-hidden="true" />
                    ) : (
                      <CircleCheck size={16} aria-hidden="true" />
                    )}
                    <div>
                      <span className="decision-section-label">{t('worklist.impactLabel')}</span>
                      <p>
                        {t(current.impact === 'unknown' ? 'worklist.unknown' : 'worklist.measured')}
                      </p>
                    </div>
                  </section>
                  {!!current.members.length && (
                    <details className="decision-scope">
                      <summary>{t('worklist.scope', { count: current.members.length })}</summary>
                      <ul>
                        {current.members.map((member) => (
                          <li key={member}>{display.memberLabel(member)}</li>
                        ))}
                      </ul>
                    </details>
                  )}
                  {current.definitions && <DecisionConsequence decision={current} />}
                  {(current.definitions || isPair(current)) && (
                    <div className="decision-definition-evidence">
                      {display.metrics.length > 0 && (
                        <section>
                          <h4>
                            {t(
                              isPair(current)
                                ? 'decisionText.pairDefinitions'
                                : 'decisionText.currentDefinition',
                            )}
                          </h4>
                          {display.metrics.map((metric) => (
                            <div key={metric.id}>
                              <strong>{shownLabel(metric, metric.name)}</strong>
                              <p>
                                {describeMetric(
                                  metric,
                                  snapshot?.tables.find((table) => table.id === metric.table),
                                  snapshot?.metrics,
                                )}
                              </p>
                            </div>
                          ))}
                        </section>
                      )}
                      {current.definitions?.documents.map((document) => {
                        const said = pickKept(
                          { label: current.definitions?.word, description: document.meaning },
                          document.texts,
                        );
                        return (
                          <section key={document.document_id} className="decision-document">
                            {said.state === 'ready' && (
                              <p lang={said.language}>{said.description}</p>
                            )}
                            <PreparingMark picked={said} />
                            <details>
                              <summary>
                                {t('decisionText.documentOriginal')} ·{' '}
                                {document.document_name || document.document_id}
                              </summary>
                              <p lang={document.texts?.base}>{document.meaning}</p>
                            </details>
                          </section>
                        );
                      })}
                    </div>
                  )}
                  {(display.title !== current.title || display.reason !== current.reason) && (
                    <details className="decision-original">
                      <summary>{t('decisionText.originalEvidence')}</summary>
                      <strong>{current.title}</strong>
                      <p>{current.reason}</p>
                    </details>
                  )}
                  {current.assignee && (
                    <p>
                      {t('worklist.assignee')}: {current.assignee}
                    </p>
                  )}
                  {current.defer_reason && !managing && (
                    <p>
                      {t('worklist.reason')}: {current.defer_reason}
                    </p>
                  )}
                  {managing && (
                    <div className="decision-inbox-management">
                      <label>
                        {t('worklist.reason')}
                        <textarea
                          autoFocus
                          disabled={save.isPending}
                          value={reason}
                          onChange={(event) => setReason(event.target.value)}
                        />
                      </label>
                      <label>
                        {t('worklist.assignee')}
                        <input
                          disabled={save.isPending}
                          value={assignee}
                          onChange={(event) => setAssignee(event.target.value)}
                        />
                      </label>
                      <div className="decision-inbox-actions">
                        <Button
                          disabled={!reason.trim() || save.isPending}
                          onClick={() => save.mutate('deferred')}
                        >
                          {t('worklist.defer')}
                        </Button>
                        <Button
                          variant="secondary"
                          disabled={!reason.trim() || save.isPending}
                          onClick={() => save.mutate('open')}
                        >
                          {t('worklist.reopen')}
                        </Button>
                        <Button
                          variant="secondary"
                          disabled={save.isPending}
                          onClick={() => {
                            setManaging(false);
                            save.reset();
                          }}
                        >
                          {t('worklist.cancelManagement')}
                        </Button>
                      </div>
                    </div>
                  )}
                  {(save.isError || prepare.isError) && (
                    <LoadError error={save.error ?? prepare.error} />
                  )}
                </div>
                <footer className="decision-inbox-actions decision-inbox-actionbar">
                  <Button
                    variant={managing ? 'secondary' : 'primary'}
                    disabled={prepare.isPending || save.isPending || searchInput.trim() !== search}
                    onClick={() => {
                      if (current.changes?.length) prepare.mutate(current);
                      else {
                        onClose();
                        onOpen(current.kind, current.aliases?.[0] ?? current.id);
                      }
                    }}
                  >
                    {t('worklist.review')}
                    <ArrowUpRight size={15} aria-hidden="true" />
                  </Button>
                  {canEdit && (
                    <Button
                      variant="secondary"
                      disabled={save.isPending || searchInput.trim() !== search}
                      onClick={() => {
                        setSelected(current);
                        setSelectionScope(displayedScope);
                        setManaging(true);
                        setAssignee(current.assignee);
                        setReason(current.defer_reason ?? '');
                        save.reset();
                      }}
                    >
                      <SlidersHorizontal size={14} aria-hidden="true" />
                      {t('worklist.manage')}
                    </Button>
                  )}
                </footer>
              </article>
            )}
          </div>
        )}
        {data && (offset > 0 || data.next != null) && (
          <nav className="decision-inbox-pagination" aria-label={t('worklist.pagination')}>
            <span>{range}</span>
            <div className="decision-pagination-controls">
              <Button
                variant="secondary"
                aria-label={t('registry.first')}
                disabled={!offset || list.isFetching}
                onClick={() => setOffset(0)}
              >
                <ChevronsLeft size={15} aria-hidden="true" />
                <span className="decision-first-label">{t('registry.first')}</span>
              </Button>
              <Button
                variant="secondary"
                aria-label={t('previous')}
                disabled={!offset || list.isFetching}
                onClick={() => setOffset(Math.max(0, offset - 20))}
              >
                <ChevronLeft size={15} aria-hidden="true" />
              </Button>
              <Button
                variant="secondary"
                disabled={data.next == null || list.isFetching}
                onClick={() => setOffset(data!.next!)}
              >
                {t('registry.next')}
                <ChevronRight size={15} aria-hidden="true" />
              </Button>
            </div>
          </nav>
        )}
      </div>
    </DecisionFrame>
  );
}
