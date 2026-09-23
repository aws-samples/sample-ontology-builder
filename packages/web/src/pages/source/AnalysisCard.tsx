import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { RefreshCw } from 'lucide-react';
import { Button } from '../../components/Button';
import { analysesApi, formatBytes, type AnalysisRun, type TableStatus } from '../../lib/analyses';

const STAGES: Record<string, string> = {
  queued: '대기 중',
  profile: '테이블 프로파일링',
  done: '완료',
};

const TABLE_STATUS: Record<TableStatus, string> = {
  profiled: '완료',
  partial: '일부',
  skipped_budget: '예산 초과',
  failed: '실패',
};

const dateTime = new Intl.DateTimeFormat('ko', { dateStyle: 'medium', timeStyle: 'short' });

function counts(run: AnalysisRun) {
  const by = (status: TableStatus) => run.tables.filter((t) => t.status === status).length;
  return (Object.keys(TABLE_STATUS) as TableStatus[])
    .map((status) => [status, by(status)] as const)
    .filter(([, n]) => n > 0);
}

export function useLatestAnalysis(projectId: string, sourceId: string) {
  return useQuery({
    queryKey: ['analyses', projectId, sourceId],
    queryFn: () => analysesApi.list(projectId, sourceId),
    select: (data) => data.analyses[0],
    refetchInterval: (query) =>
      query.state.data?.analyses[0]?.status === 'running' ? 5000 : false,
  });
}

export function AnalysisCard({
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

  return (
    <section className="analysis-card" aria-label="초기 분석">
      <header>
        <div>
          <h2>초기 분석</h2>
          {run ? (
            <p className="analysis-status" data-status={run.status}>
              <span className="analysis-dot" aria-hidden="true" />
              {run.status === 'running'
                ? `${STAGES[run.stage] ?? run.stage} 중`
                : run.status === 'succeeded'
                  ? '완료'
                  : '실패'}
              <span className="analysis-when">
                {dateTime.format(new Date(run.finished_at ?? run.started_at))}
              </span>
            </p>
          ) : (
            <p className="analysis-status">
              {latest.isPending ? '불러오는 중' : '아직 분석하지 않았습니다.'}
            </p>
          )}
        </div>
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
        <dl className="analysis-facts">
          <div>
            <dt>테이블</dt>
            <dd>
              {run.status === 'running' && run.stage !== 'done'
                ? `${run.table_count}개 분석 중`
                : `${run.tables.length} / ${run.table_count}`}
            </dd>
          </div>
          {counts(run).map(([status, n]) => (
            <div key={status} data-status={status}>
              <dt>{TABLE_STATUS[status]}</dt>
              <dd>{n}</dd>
            </div>
          ))}
          <div>
            <dt>스캔</dt>
            <dd>
              {formatBytes(run.scanned_bytes)} / {formatBytes(run.budget_bytes)}
            </dd>
          </div>
        </dl>
      )}
      {run?.error && (
        <p className="form-error" role="alert">
          {run.error}
        </p>
      )}
    </section>
  );
}
