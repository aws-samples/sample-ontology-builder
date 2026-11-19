import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowLeft, ArrowRight, FlaskConical, ListChecks, Plus, Search } from 'lucide-react';
import { lazy, Suspense, useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import { LoadError } from '../../components/LoadError';
import {
  evaluationKeys,
  evaluationsApi,
  referenceInput,
  type ReferenceCase,
} from '../../lib/evaluations';
import {
  changeTables,
  knowledgeApi,
  type Change,
  type KnowledgeSnapshot,
} from '../../lib/knowledge';
import { questionsApi } from '../../lib/questions';
import { keys } from '../../lib/query-keys';
import { useRealtimeQuery } from '../../lib/useRealtime';
import { liveInterval } from '../../lib/realtime';
import { EvaluationLaunch, launchDefaults } from './EvaluationLaunch';
import { EvaluationLoading } from './EvaluationLoading';
import { EvaluationPager } from './EvaluationPager';
import { EvaluationResults } from './EvaluationResults';
import { EvaluationRunList, newestFirst } from './EvaluationRunList';
import { ReferenceEditor } from './ReferenceEditor';
import { ReferenceCaseList } from './ReferenceCaseList';
import './evaluation.css';

const EvaluationRegistration = lazy(() => import('./EvaluationRegistration'));

export type EvaluationContext = {
  projectId: string;
  snapshot?: KnowledgeSnapshot;
  canEdit: boolean;
  changes?: Change[];
  applies?: string[];
  initialRunId?: string;
};

export function EvaluationButton(props: EvaluationContext) {
  const { t } = useTranslation('evaluation');
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button variant="secondary" onClick={() => setOpen(true)}>
        <FlaskConical size={14} />
        {t('title')}
      </Button>
      <EvaluationDialog {...props} open={open} onClose={() => setOpen(false)} />
    </>
  );
}

export function EvaluationDialog({
  open,
  onClose,
  ...props
}: EvaluationContext & {
  open: boolean;
  onClose: () => void;
}) {
  const { t } = useTranslation('evaluation');
  return (
    <Dialog open={open} onClose={onClose} title={t('title')} className="evaluation-dialog">
      {open && <EvaluationWorkspace {...props} />}
    </Dialog>
  );
}

function EvaluationWorkspace({
  projectId,
  snapshot,
  canEdit,
  changes = [],
  applies = [],
  initialRunId,
}: EvaluationContext) {
  const { t } = useTranslation('evaluation');
  const cache = useQueryClient();
  const [tab, setTab] = useState<'cases' | 'runs' | 'register'>(initialRunId ? 'runs' : 'cases');
  // The box holds what is typed; the query follows it once typing pauses.
  const [typed, setTyped] = useState('');
  const [words, setWords] = useState('');
  const [archived, setArchived] = useState(false);
  const [selected, setSelected] = useState<
    Map<string, Pick<ReferenceCase, 'id' | 'revision' | 'title'>>
  >(new Map());
  const [cursors, setCursors] = useState(['']);
  const cursor = cursors.at(-1) ?? '';
  const [launch, setLaunch] = useState(launchDefaults);
  const [editor, setEditor] = useState<ReferenceCase | 'new' | null>(null);
  const [runId, setRunId] = useState<string | null>(initialRunId ?? null);
  const live = useRealtimeQuery(projectId, 'evaluation', evaluationKeys.runs(projectId));
  useEffect(() => {
    const query = typed.trim();
    if (query === words) return;
    const timer = setTimeout(() => {
      setWords(query);
      setCursors(['']);
    }, 300);
    return () => clearTimeout(timer);
  }, [typed, words]);
  const cases = useQuery({
    queryKey: [...evaluationKeys.cases(projectId), words, archived, cursor],
    queryFn: () => evaluationsApi.cases(projectId, { words, archived, before: cursor }),
    // A new search or page keeps the current list (and the search box) on screen.
    placeholderData: keepPreviousData,
  });
  const runs = useQuery({
    queryKey: evaluationKeys.runs(projectId),
    queryFn: () => evaluationsApi.runs(projectId),
    refetchInterval: (q) => {
      const running = Boolean(
        q.state.data?.runs.some((r) => ['queued', 'running'].includes(r.status)),
      );
      return liveInterval(live, running, running ? 2500 : false);
    },
  });
  const options = useQuery({
    queryKey: keys.questionOptions(projectId),
    queryFn: () => questionsApi.options(projectId),
  });
  const pending = useQuery({
    queryKey: keys.knowledge.changes(projectId),
    queryFn: () => knowledgeApi.changes(projectId),
    enabled: applies.length > 0,
  });
  const allChanges = [
    ...changes,
    ...(pending.data?.changes ?? [])
      .filter((s) => applies.includes(s.id))
      .flatMap((s) => s.changes),
  ];
  const affectedTables = new Set(
    snapshot ? allChanges.flatMap((c) => changeTables(c, snapshot)) : [],
  );
  const affectedRefs = new Set(
    allChanges.flatMap((c) =>
      'metric' in c
        ? [`metric:${c.metric}`]
        : c.kind === 'term.add'
          ? [`term:${c.term.term}`]
          : 'term' in c
            ? [`term:${c.term}`]
            : [],
    ),
  );
  const items = (cases.data?.cases ?? []).filter((c) => archived || !c.archived);
  const editing = tab === 'cases' && editor !== null;
  const empty =
    !cases.isPending &&
    !cases.isError &&
    !(cases.data?.total ?? cases.data?.cases?.length ?? 0) &&
    !words &&
    !typed;
  const related = items.filter(
    (c) =>
      !c.archived &&
      ((c.tables ?? []).some((table) => affectedTables.has(table)) ||
        (c.knowledge_refs ?? []).some((ref) => affectedRefs.has(ref))),
  );
  const shown = items.filter((c) =>
    `${c.title} ${c.question} ${c.suite} ${(c.tables ?? []).join(' ')}`
      .toLowerCase()
      .includes(words.toLowerCase()),
  );
  const chosen = [...selected.values()];
  // The run shown beside the list: the one picked, else the newest.
  const openRun = runId ?? newestFirst(runs.data?.runs ?? [])[0]?.id ?? null;
  // Another run starts at the top of its own pane, not where the last one was read.
  const detail = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (detail.current) detail.current.scrollTop = 0;
  }, [openRun]);
  const page = cursors.length;
  const next = cases.data?.next;
  // The total counts every case, so the page count is an estimate until the last page.
  const pages = next
    ? Math.max(page + 1, Math.ceil((cases.data?.total ?? 0) / (cases.data?.cases.length || 1)))
    : page;
  const archive = useMutation({
    mutationFn: (c: ReferenceCase) => {
      const input = referenceInput(c);
      return evaluationsApi.save(projectId, { ...input, archived: !c.archived }, c);
    },
    onSuccess: (saved) => {
      if (saved.archived)
        setSelected((old) => {
          const next = new Map(old);
          next.delete(saved.id);
          return next;
        });
      void cache.invalidateQueries({ queryKey: evaluationKeys.cases(projectId) });
    },
  });
  const pick = (case_: ReferenceCase) =>
    setSelected((before) => {
      const next = new Map(before);
      if (next.has(case_.id)) next.delete(case_.id);
      else if (next.size < 200)
        next.set(case_.id, { id: case_.id, revision: case_.revision, title: case_.title });
      return next;
    });
  const choose = (references: ReferenceCase[]) =>
    setSelected(
      new Map(
        references
          .filter((c) => !c.archived)
          .slice(0, 200)
          .map((c) => [c.id, c]),
      ),
    );
  return (
    <div className="evaluation-workspace" data-editing={editing || undefined}>
      {editing ? (
        <header className="reference-heading">
          <button type="button" onClick={() => setEditor(null)}>
            <ArrowLeft size={15} aria-hidden="true" />
            {t('editor.back')}
          </button>
          <h3>{t(editor === 'new' ? 'add' : 'editor.editTitle')}</h3>
          <p>{t('editor.intro')}</p>
        </header>
      ) : (
        <p className="field-hint">{t('intro')}</p>
      )}
      {(changes.length > 0 || applies.length > 0) && (
        <p className="evaluation-draft">{t('draft', { count: allChanges.length })}</p>
      )}
      {!editing && (
        <div className="evaluation-actions evaluation-navigation">
          <button type="button" aria-pressed={tab === 'cases'} onClick={() => setTab('cases')}>
            {t('cases')}
          </button>
          <button type="button" aria-pressed={tab === 'runs'} onClick={() => setTab('runs')}>
            {t('runs')}
          </button>
          {canEdit && (
            <button
              type="button"
              aria-pressed={tab === 'register'}
              onClick={() => setTab('register')}
            >
              {t('registration.start')}
            </button>
          )}
          {canEdit && tab !== 'register' && !cases.isPending && (!empty || tab === 'runs') && (
            <Button
              variant="secondary"
              onClick={() => {
                setEditor('new');
                setTab('cases');
              }}
            >
              <Plus size={14} />
              {t('add')}
            </Button>
          )}
        </div>
      )}
      <div className="evaluation-tab-content" data-tab={tab}>
        {!editing &&
          tab === 'cases' &&
          canEdit &&
          (changes.length > 0 || applies.length > 0) &&
          (related.length > 0 ? (
            <Button variant="secondary" onClick={() => choose(related)}>
              {t('related', { count: related.length })}
            </Button>
          ) : (
            <p className="field-hint">{t('noRelated')}</p>
          ))}
        {tab === 'cases' &&
          (editor ? (
            <ReferenceEditor
              projectId={projectId}
              key={editor === 'new' ? 'new' : editor.id}
              current={editor === 'new' ? undefined : editor}
              seed={
                editor === 'new'
                  ? {
                      tables: [...affectedTables],
                      knowledge_refs: [...affectedRefs],
                    }
                  : undefined
              }
              onCancel={() => setEditor(null)}
              onSaved={(c) => {
                setEditor(null);
                setSelected(
                  (before) =>
                    new Map(
                      [
                        ...before,
                        [c.id, { id: c.id, revision: c.revision, title: c.title }] as const,
                      ].slice(0, 200),
                    ),
                );
                setTyped('');
                setWords('');
                setCursors(['']);
              }}
            />
          ) : (
            <>
              {!empty && !cases.isPending && (
                <div className="evaluation-list-tools">
                  <label className="evaluation-search">
                    <Search size={16} />
                    <input
                      type="search"
                      aria-label={t('search')}
                      placeholder={t('search')}
                      value={typed}
                      onChange={(e) => setTyped(e.target.value)}
                    />
                  </label>
                  {(cases.data?.total ?? items.length) > 0 && (
                    <label className="reference-checkbox">
                      <input
                        type="checkbox"
                        checked={archived}
                        onChange={(e) => {
                          setArchived(e.target.checked);
                          setCursors(['']);
                        }}
                      />
                      {t('archived')}
                    </label>
                  )}
                </div>
              )}
              {cases.isError && (
                <LoadError error={cases.error} onRetry={() => void cases.refetch()} />
              )}
              {cases.isPending && <EvaluationLoading />}
              {empty && (
                <section className="evaluation-empty-state">
                  <div className="evaluation-empty-mark">
                    <ListChecks size={27} aria-hidden="true" />
                  </div>
                  <h3>{t('editor.emptyTitle')}</h3>
                  <p>{t('editor.emptyHint')}</p>
                  <div className="evaluation-empty-steps" aria-hidden="true">
                    <span>{t('editor.stepQuestion')}</span>
                    <ArrowRight size={13} />
                    <span>{t('editor.stepExpectation')}</span>
                    <ArrowRight size={13} />
                    <span>{t('editor.stepCompare')}</span>
                  </div>
                  {canEdit && (
                    <Button onClick={() => setEditor('new')}>
                      <Plus size={14} aria-hidden="true" />
                      {t('editor.emptyAction')}
                    </Button>
                  )}
                </section>
              )}
              {canEdit && !!items.length && (
                <div className="evaluation-actions">
                  <button type="button" onClick={() => choose(shown)}>
                    {t('choose')}
                  </button>
                  <button type="button" onClick={() => setSelected(new Map())}>
                    {t('clear')}
                  </button>
                  <span>{t('selected', { count: chosen.length })}</span>
                </div>
              )}
              <ReferenceCaseList
                projectId={projectId}
                items={shown}
                canEdit={canEdit}
                selected={new Set(selected.keys())}
                onPick={pick}
                onEdit={setEditor}
                onArchive={(c) => archive.mutate(c)}
                busy={archive.isPending}
                unpaired={new Set(cases.data?.unpaired ?? [])}
              />
              {(page > 1 || next) && (
                <EvaluationPager
                  label={t('casePages')}
                  position={`${page} / ${pages}`}
                  hasPrevious={page > 1}
                  hasNext={Boolean(next)}
                  onPrevious={() => setCursors((old) => old.slice(0, -1))}
                  onNext={() => next && setCursors((old) => [...old, next])}
                />
              )}
              {!empty && !cases.isPending && !cases.isError && !shown.length && (
                <p>{t('noMatch')}</p>
              )}
              {canEdit && (!!items.length || chosen.length > 0) && (
                <EvaluationLaunch
                  projectId={projectId}
                  snapshot={snapshot}
                  chosen={chosen}
                  changes={changes}
                  applies={applies}
                  models={options.data?.models ?? []}
                  settings={launch}
                  onSettings={setLaunch}
                  onStarted={(id) => {
                    setRunId(id);
                    setTab('runs');
                  }}
                />
              )}
              {archive.error && (
                <p role="alert" className="form-error">
                  {archive.error.message}
                </p>
              )}
            </>
          ))}
        {tab === 'runs' && (
          <>
            {runs.isError && <LoadError error={runs.error} onRetry={() => void runs.refetch()} />}
            {runs.isPending && !openRun && <EvaluationLoading />}
            {!runs.isPending && !runs.data?.runs.length && !runs.isError && !openRun && (
              <section className="evaluation-empty-state">
                <div className="evaluation-empty-mark">
                  <FlaskConical size={27} aria-hidden="true" />
                </div>
                <h3>{t('noRuns')}</h3>
              </section>
            )}
            {openRun && (
              <div className="evaluation-runs">
                {runs.isPending ? (
                  <EvaluationLoading label={t('runList')} />
                ) : (
                  <EvaluationRunList
                    runs={runs.data?.runs ?? []}
                    current={openRun}
                    onOpen={setRunId}
                  />
                )}
                <div className="evaluation-run-detail" ref={detail}>
                  <EvaluationResults
                    key={openRun}
                    projectId={projectId}
                    runId={openRun}
                    models={options.data?.models}
                    canEdit={canEdit}
                    onReference={(id) => {
                      void evaluationsApi.case(projectId, id).then((value) => {
                        setEditor(value);
                        setTab('cases');
                      });
                    }}
                    onRun={setRunId}
                  />
                </div>
              </div>
            )}
          </>
        )}
        {tab === 'register' && canEdit && (
          <Suspense fallback={<EvaluationLoading />}>
            <EvaluationRegistration key={projectId} projectId={projectId} />
          </Suspense>
        )}
      </div>
    </div>
  );
}
