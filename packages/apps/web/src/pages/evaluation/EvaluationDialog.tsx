import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowLeft, ArrowRight, FlaskConical, ListChecks, Plus, Search } from 'lucide-react';
import { useState } from 'react';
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
import { EvaluationResults } from './EvaluationResults';
import { ReferenceEditor } from './ReferenceEditor';
import { ReferenceHistory } from './ReferenceHistory';
import './evaluation.css';

export type EvaluationContext = {
  projectId: string;
  snapshot?: KnowledgeSnapshot;
  canEdit: boolean;
  changes?: Change[];
  applies?: string[];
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
}: EvaluationContext) {
  const { t } = useTranslation('evaluation');
  const cache = useQueryClient();
  const [tab, setTab] = useState<'cases' | 'runs'>('cases');
  const [words, setWords] = useState('');
  const [archived, setArchived] = useState(false);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [editor, setEditor] = useState<ReferenceCase | 'new' | null>(null);
  const [model, setModel] = useState('');
  const [candidate, setCandidate] = useState('');
  const [compare, setCompare] = useState(false);
  const [runId, setRunId] = useState<string | null>(null);
  const cases = useQuery({
    queryKey: evaluationKeys.cases(projectId),
    queryFn: () => evaluationsApi.cases(projectId),
  });
  const runs = useQuery({
    queryKey: evaluationKeys.runs(projectId),
    queryFn: () => evaluationsApi.runs(projectId),
    refetchInterval: (q) =>
      q.state.data?.runs.some((r) => ['queued', 'running'].includes(r.status)) ? 2500 : false,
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
  const empty = !cases.isPending && !cases.isError && !(cases.data?.cases ?? []).length;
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
  const chosen = items.filter((c) => !c.archived && selected.has(c.id));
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
      }),
    onSuccess: (run) => {
      setRunId(run.id);
      setTab('runs');
      void cache.invalidateQueries({ queryKey: evaluationKeys.runs(projectId) });
    },
  });
  const archive = useMutation({
    mutationFn: (c: ReferenceCase) => {
      const input = referenceInput(c);
      return evaluationsApi.save(projectId, { ...input, archived: !c.archived }, c);
    },
    onSuccess: () => void cache.invalidateQueries({ queryKey: evaluationKeys.cases(projectId) }),
  });
  const pick = (id: string) =>
    setSelected((before) => {
      const next = new Set(before);
      if (next.has(id)) next.delete(id);
      else if (next.size < 200) next.add(id);
      return next;
    });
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
          {canEdit && (!empty || tab === 'runs') && (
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
      {!editing &&
        canEdit &&
        (changes.length > 0 || applies.length > 0) &&
        (related.length > 0 ? (
          <Button
            variant="secondary"
            onClick={() => setSelected(new Set(related.slice(0, 200).map((c) => c.id)))}
          >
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
              setSelected((s) => new Set([...s, c.id].slice(0, 200)));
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
                    onChange={(e) => setWords(e.target.value)}
                  />
                </label>
                {(cases.data?.cases ?? []).some((c) => c.archived) && (
                  <label className="reference-checkbox">
                    <input
                      type="checkbox"
                      checked={archived}
                      onChange={(e) => setArchived(e.target.checked)}
                    />
                    {t('archived')}
                  </label>
                )}
              </div>
            )}
            {cases.isError && (
              <LoadError error={cases.error} onRetry={() => void cases.refetch()} />
            )}
            {cases.isPending && (
              <p className="evaluation-empty" role="status">
                {t('loading', { ns: 'common' })}
              </p>
            )}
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
                <button
                  type="button"
                  onClick={() => setSelected(new Set(shown.slice(0, 200).map((c) => c.id)))}
                >
                  {t('choose')}
                </button>
                <button type="button" onClick={() => setSelected(new Set())}>
                  {t('clear')}
                </button>
                <span>{t('selected', { count: chosen.length })}</span>
              </div>
            )}
            <ul className="reference-list">
              {shown.map((c) => (
                <li key={c.id}>
                  {canEdit && (
                    <input
                      type="checkbox"
                      aria-label={t('select', { title: c.title })}
                      checked={!c.archived && selected.has(c.id)}
                      disabled={c.archived}
                      onChange={() => pick(c.id)}
                    />
                  )}
                  <div>
                    <strong>{c.title}</strong>
                    {c.question !== c.title && <p>{c.question}</p>}
                    <small>
                      {c.suite} · {t(`source.${c.reference_source ?? 'business'}`)} ·{' '}
                      {c.checks.map((v) => t(`types.${v.kind}`)).join(' · ')}
                    </small>
                    <details className="reference-expectations">
                      <summary>{t('checks')}</summary>
                      <ul>
                        {c.checks.map((check, i) => (
                          <li key={i}>
                            <strong>{t(`types.${check.kind}`)}</strong>
                            {check.value && <pre>{check.value}</pre>}
                            {(check.minimum != null || check.maximum != null) && (
                              <p>
                                {check.minimum ?? '−∞'} ≤ {check.column || '…'} ≤{' '}
                                {check.maximum ?? '∞'}
                              </p>
                            )}
                          </li>
                        ))}
                      </ul>
                    </details>
                    <ReferenceHistory
                      projectId={projectId}
                      reference={c}
                      onRestore={
                        canEdit ? (old) => setEditor({ ...old, revision: c.revision }) : undefined
                      }
                    />
                  </div>
                  {canEdit && (
                    <div className="reference-row-actions">
                      <button type="button" onClick={() => setEditor(c)}>
                        {t('edit')}
                      </button>
                      <button
                        type="button"
                        disabled={archive.isPending}
                        onClick={() => archive.mutate(c)}
                      >
                        {t(c.archived ? 'restore' : 'archive')}
                      </button>
                    </div>
                  )}
                </li>
              ))}
            </ul>
            {!empty && !cases.isPending && !cases.isError && !shown.length && <p>{t('noMatch')}</p>}
            {canEdit && !!items.length && (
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
                <p className="field-hint">{t('live')}</p>
                <Button
                  disabled={chosen.length === 0 || !snapshot || start.isPending}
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
          {!runs.isPending && !runs.data?.runs.length && !runs.isError && <p>{t('noRuns')}</p>}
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
                  {new Date(run.created_at).toLocaleString()} ·{' '}
                  {t(`status.${run.status as 'completed'}`)}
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
            />
          )}
        </>
      )}
    </div>
  );
}
