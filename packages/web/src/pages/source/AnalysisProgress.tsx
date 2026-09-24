import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Check, RefreshCw } from 'lucide-react';
import { Button } from '../../components/Button';
import { refetchWhile } from '../../lib/activity';
import { analysesApi, formatBytes, type AnalysisRun, type TableStatus } from '../../lib/analyses';

const dateTime = new Intl.DateTimeFormat('ko', { dateStyle: 'medium', timeStyle: 'short' });

const STEPS = [
  { stage: 'profile', title: '프로파일', what: '테이블마다 표본을 읽어 값의 분포를 잽니다' },
  { stage: 'link', title: '관계 발견', what: '값을 서로 비교해 실제로 이어지는 컬럼을 찾습니다' },
  { stage: 'interpret', title: '의미 해석', what: '테이블·컬럼의 의미와 계산할 지표를 정합니다' },
  {
    stage: 'publish',
    title: '검증·반영',
    what: '지표를 실제로 실행해 보고 새 지식 버전으로 반영합니다',
  },
] as const;

const TABLE_STATUS: Record<TableStatus, string> = {
  profiled: '완료',
  partial: '일부 컬럼',
  skipped_budget: '예산 초과',
  failed: '실패',
};

function stepState(run: AnalysisRun, index: number): 'done' | 'active' | 'waiting' | 'failed' {
  if (run.status === 'succeeded') return 'done';
  const current = STEPS.findIndex((s) => s.stage === run.stage);
  const at = current === -1 ? 0 : current;
  if (index < at) return 'done';
  if (index === at) return run.status === 'failed' ? 'failed' : 'active';
  return 'waiting';
}

function stepResult(run: AnalysisRun, stage: (typeof STEPS)[number]['stage']): string {
  if (stage === 'profile') {
    const done = run.tables.length || run.profiled_done;
    return `${done}/${run.table_count}개 · ${formatBytes(run.scanned_bytes)} 읽음`;
  }
  if (stage === 'link') {
    const joins = run.relationships.join ?? 0;
    return joins ? `조인 ${joins}개 · 공유 값 ${run.relationships.shared_domain ?? 0}개` : '';
  }
  if (stage === 'interpret') {
    return run.interpreted
      ? `${run.interpreted}개 해석 · 지표 ${run.metrics}개`
      : `${run.interpreted_done}/${run.table_count}개 해석`;
  }
  return run.knowledge_version ? `지식 v${run.knowledge_version} 반영` : '';
}

function explain(status: TableStatus, error: string): string {
  const column = /stream '\.?(\w+)'/.exec(error)?.[1];
  if (status === 'partial') {
    return column
      ? `일부 파일에서 ${column} 컬럼을 읽지 못해 이 컬럼만 빼고 분석했습니다.`
      : '읽지 못한 컬럼을 빼고 분석했습니다.';
  }
  if (status === 'skipped_budget') return '스캔 예산을 다 써서 이 테이블은 건너뛰었습니다.';
  return '이 테이블을 읽지 못했습니다.';
}

export function useLatestAnalysis(projectId: string, sourceId: string) {
  return useQuery({
    queryKey: ['analyses', projectId, sourceId],
    queryFn: () => analysesApi.list(projectId, sourceId),
    select: (data) => data.analyses[0],
    refetchInterval: (query) => refetchWhile(query.state.data?.analyses[0]?.status === 'running'),
  });
}

/**
 * The analysis run that made a proposal: the one it names, or, for a proposal recorded
 * before runs were named, the source's latest analysis that published knowledge (each
 * re-analysis replaces the proposals, so theirs are that run's).
 */
export function useProposingAnalysis(projectId: string, sourceId: string, runId: string | null) {
  return useQuery({
    queryKey: ['analyses', projectId, sourceId],
    queryFn: () => analysesApi.list(projectId, sourceId),
    select: (data) =>
      runId
        ? data.analyses.find((run) => run.id === runId)
        : data.analyses.find((run) => run.status === 'succeeded' && run.knowledge_version !== null),
  });
}

export function AnalysisProgress({
  projectId,
  sourceId,
  canEdit,
}: {
  projectId: string;
  sourceId: string;
  canEdit: boolean;
}) {
  const queryClient = useQueryClient();
  const latest = useLatestAnalysis(projectId, sourceId);
  const start = useMutation({
    mutationFn: () => analysesApi.start(projectId, sourceId),
    onSettled: () => queryClient.invalidateQueries({ queryKey: ['analyses', projectId, sourceId] }),
  });
  const run = latest.data;
  const problems = run?.tables.filter((t) => t.status !== 'profiled') ?? [];
  return (
    <section className="analysis-progress" aria-label="분석">
      <header>
        <p className="analysis-status" data-status={run?.status}>
          <span className="analysis-dot" aria-hidden="true" />
          {!run
            ? latest.isPending
              ? '불러오는 중'
              : '아직 분석하지 않았습니다.'
            : run.status === 'running'
              ? '분석 중'
              : run.status === 'succeeded'
                ? '분석 완료'
                : '분석 실패'}
          {run && (
            <span className="analysis-when">
              {dateTime.format(new Date(run.finished_at ?? run.started_at))}
            </span>
          )}
        </p>
        {canEdit && (
          <Button
            variant="secondary"
            onClick={() => start.mutate()}
            disabled={start.isPending || run?.status === 'running'}
          >
            <RefreshCw size={15} aria-hidden="true" />
            {run ? '다시 분석' : '분석 시작'}
          </Button>
        )}
      </header>
      {start.isError && (
        <p className="form-error" role="alert">
          {start.error.message}
        </p>
      )}
      {run && (
        <ol className="analysis-steps">
          {STEPS.map((step, index) => {
            const state = stepState(run, index);
            return (
              <li key={step.stage} data-state={state}>
                <span className="step-mark" aria-hidden="true">
                  {state === 'done' ? <Check size={14} /> : index + 1}
                </span>
                <strong>{step.title}</strong>
                <span className="step-what">{step.what}</span>
                <span className="step-result">
                  {state === 'waiting' ? '' : stepResult(run, step.stage)}
                </span>
              </li>
            );
          })}
        </ol>
      )}
      {run?.error && (
        <p className="form-error" role="alert">
          {run.error}
        </p>
      )}
      {problems.length > 0 && (
        <div className="analysis-problems">
          <h4>확인할 테이블</h4>
          <ul>
            {problems.map((t) => (
              <li key={`${t.database}.${t.table}`} data-status={t.status}>
                <code>{t.table}</code> {TABLE_STATUS[t.status]}
                <span>{explain(t.status, t.error)}</span>
                {t.error && (
                  <details>
                    <summary>원문 오류</summary>
                    <small>{t.error}</small>
                  </details>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}
