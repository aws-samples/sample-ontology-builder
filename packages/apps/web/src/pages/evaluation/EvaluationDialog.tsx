import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowLeft, ArrowRight, FlaskConical, ListChecks, Plus, Search } from 'lucide-react';
import { lazy, Suspense, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import { LoadError } from '../../components/LoadError';
import { LoaderMark } from '../../components/LoaderMark';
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
import { EvaluationResults } from './EvaluationResults';
import { ReferenceEditor } from './ReferenceEditor';
import { ReferenceCaseList } from './ReferenceCaseList';
import { locale } from '../../i18n';
import './evaluation.css';

const EvaluationRegistration = lazy(() => import('./EvaluationRegistration'));

function EvaluationLoading() {
  const { t } = useTranslation();
  return (
    <div className="evaluation-loading" role="status">
      <LoaderMark />
      <span>{t('loading')}</span>
    </div>
  );
}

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
  const [words, setWords] = useState('');
  const [archived, setArchived] = useState(false);
  const [selected, setSelected] = useState<
    Map<string, Pick<ReferenceCase, 'id' | 'revision' | 'title'>>
  >(new Map());
  const [cursors, setCursors] = useState(['']);
  const cursor = cursors.at(-1) ?? '';
  const [scanGiB, setScanGiB] = useState('10');
  const [editor, setEditor] = useState<ReferenceCase | 'new' | null>(null);
  const [model, setModel] = useState('');
  const [candidate, setCandidate] = useState('');
  const [compare, setCompare] = useState(false);
  const [runId, setRunId] = useState<string | null>(initialRunId ?? null);
  const live = useRealtimeQuery(projectId, 'evaluation', evaluationKeys.runs(projectId));
  const cases = useQuery({
    queryKey: [...evaluationKeys.cases(projectId), words, archived, cursor],
    queryFn: () => evaluationsApi.cases(projectId, { words, archived, before: cursor }),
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
    !words;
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
  const start = useMutation({
    mutationFn: () =>
      evaluationsApi.start(projectId, {
        case_ids: chosen.map((c) => c.id),
        case_revisions: Object.fromEntries(chosen.map((c) => [c.id, c.revision])),
        model_id: model,
        candidate_model_id: candidate,
        compare,
        changes,
        applies,
        base_version: snapshot?.version,
        max_scan_bytes: Math.round(Number(scanGiB) * 1024 ** 3),
      }),
    onSuccess: (run) => {
      setRunId(run.id);
      setTab('runs');
      void cache.invalidateQueries({ queryKey: evaluationKeys.all(projectId) });
    },
  });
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
                      value={words}
                      onChange={(e) => {
                        setWords(e.target.value);
                        setCursors(['']);
                      }}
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
              />
              {(cursors.length > 1 || cases.data?.next) && (
                <nav className="decision-pages" aria-label={t('casePages')}>
                  <button
                    type="button"
                    disabled={cursors.length === 1}
                    onClick={() => setCursors((old) => old.slice(0, -1))}
                  >
                    {t('previous')}
                  </button>
                  <span>{cursors.length}</span>
                  <button
                    type="button"
                    disabled={!cases.data?.next}
                    onClick={() => setCursors((old) => [...old, cases.data!.next!])}
                  >
                    {t('next')}
                  </button>
                </nav>
              )}
              {!empty && !cases.isPending && !cases.isError && !shown.length && (
                <p>{t('noMatch')}</p>
              )}
              {canEdit && (!!items.length || chosen.length > 0) && (
                <section className="evaluation-launch">
                  <div className="reference-ranges">
                    <label>
                      {t('model')}
                      <select value={model} onChange={(e) => setModel(e.target.value)}>
                        <option value="">{t('defaultModel')}</option>
                        {(options.data?.models ?? []).map((m) => (
                          <option key={m.id} value={m.id}>
                            {m.label}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label>
                      {t('candidateModel')}
                      <select value={candidate} onChange={(e) => setCandidate(e.target.value)}>
                        <option value="">{t('sameModel')}</option>
                        {(options.data?.models ?? []).map((m) => (
                          <option key={m.id} value={m.id}>
                            {m.label}
                          </option>
                        ))}
                      </select>
                    </label>
                  </div>
                  <label className="reference-checkbox">
                    <input
                      type="checkbox"
                      checked={compare}
                      onChange={(e) => setCompare(e.target.checked)}
                    />
                    {t('compare')}
                  </label>
                  <label className="reference-field evaluation-budget">
                    {t('scanBudget')}
                    <input
                      type="number"
                      min={0.01}
                      max={100}
                      step={0.1}
                      value={scanGiB}
                      onChange={(e) => setScanGiB(e.target.value)}
                    />
                  </label>
                  <p className="field-hint">{t('live')}</p>
                  <Button
                    disabled={
                      chosen.length === 0 ||
                      !snapshot ||
                      start.isPending ||
                      !(Number(scanGiB) > 0 && Number(scanGiB) <= 100)
                    }
                    onClick={() => start.mutate()}
                  >
                    {t(start.isPending ? 'starting' : 'run')}
                  </Button>
                </section>
              )}
              {(start.error ?? archive.error) && (
                <p role="alert" className="form-error">
                  {(start.error ?? archive.error)?.message}
                </p>
              )}
            </>
          ))}
        {tab === 'runs' && (
          <>
            {runs.isError && <LoadError error={runs.error} onRetry={() => void runs.refetch()} />}
            {runs.isPending && <EvaluationLoading />}
            {!runs.isPending && !runs.data?.runs.length && !runs.isError && (
              <section className="evaluation-empty-state">
                <div className="evaluation-empty-mark">
                  <FlaskConical size={27} aria-hidden="true" />
                </div>
                <h3>{t('noRuns')}</h3>
              </section>
            )}
            <div className="evaluation-run-list">
              {(runs.data?.runs ?? []).map((run) => (
                <button
                  key={run.id}
                  type="button"
                  aria-label={t('openRun', { id: run.id })}
                  aria-pressed={runId === run.id}
                  onClick={() => setRunId(run.id)}
                >
                  <strong>
                    {new Date(run.created_at).toLocaleString(locale())} ·{' '}
                    {t(`status.${run.status}`)}
                  </strong>
                  <span>{t('scope', { version: run.base_version, count: run.cases })}</span>
                  <span>{t('summary', run)}</span>
                  {run.compare && <span>{t('changes', run)}</span>}
                </button>
              ))}
            </div>
            {runId && (
              <EvaluationResults
                key={runId}
                projectId={projectId}
                runId={runId}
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
