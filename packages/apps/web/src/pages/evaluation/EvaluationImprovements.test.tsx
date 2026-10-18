import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, test, vi } from 'vitest';
import { improvementApi, type ImprovementReport } from '../../lib/evaluation-improvements';
import { EvaluationImprovements } from './EvaluationImprovements';

afterEach(() => vi.restoreAllMocks());

const report: ImprovementReport = {
  run_id: 'run',
  run_revision: 1,
  generation_count: 1,
  holdout_count: 1,
  generation_case_ids: ['generation'],
  diagnoses: [
    {
      case_id: 'generation',
      case_revision: 1,
      question: '매출 기준은 무엇인가요?',
      primary_cause: 'other',
      certainty: 'insufficient_evidence',
      kind: 'product',
      rationale: '실행 근거가 부족합니다.',
      observations: [],
      missing_evidence: ['execution'],
      evidence_manifest: '',
    },
    {
      case_id: 'heldout',
      case_revision: 1,
      question: '검증용 질문',
      primary_cause: 'grader.limit',
      certainty: 'hypothesis',
      kind: 'reference',
      rationale: '평가 기준을 확인하세요.',
      observations: [],
      missing_evidence: [],
      evidence_manifest: '',
    },
  ],
  proposals: [],
};

function mount(canEdit = true, onReference = vi.fn()) {
  vi.spyOn(improvementApi, 'report').mockResolvedValue(report);
  const model = vi.spyOn(improvementApi, 'diagnose').mockResolvedValue({});
  const documents = vi.spyOn(improvementApi, 'documents').mockResolvedValue({ documents: [] });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <EvaluationImprovements
        projectId="p"
        runId="run"
        canEdit={canEdit}
        onReference={onReference}
      />
    </QueryClientProvider>,
  );
  return { model, documents, onReference };
}

test('rules load without paid work, and only generation cases enter model diagnosis', async () => {
  const user = userEvent.setup();
  const { model, documents, onReference } = mount();
  await screen.findByText('매출 기준은 무엇인가요?');
  expect(model).not.toHaveBeenCalled();
  expect(documents).not.toHaveBeenCalled();
  expect(screen.getByRole('button', { name: '모델 진단' })).toBeDisabled();
  expect(screen.getAllByRole('checkbox')).toHaveLength(1);
  await user.type(screen.getByRole('spinbutton', { name: '모델 비용 상한 (USD)' }), '0.25');
  await user.click(screen.getByRole('button', { name: '모델 진단' }));
  await waitFor(() =>
    expect(model).toHaveBeenCalledWith('p', 'run', {
      run_revision: 1,
      case_ids: ['generation'],
      max_usd: 0.25,
      retry: false,
    }),
  );
  await user.click(screen.getByRole('button', { name: '기준 문항 확인·편집' }));
  expect(onReference).toHaveBeenCalledWith('heldout');
});

test('viewers see observations but cannot start diagnosis or create drafts', async () => {
  const { model, documents } = mount(false);
  await screen.findByText('매출 기준은 무엇인가요?');
  expect(screen.queryByRole('button', { name: '모델 진단' })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: '문서 근거로 초안' })).not.toBeInTheDocument();
  expect(model).not.toHaveBeenCalled();
  expect(documents).not.toHaveBeenCalled();
});
