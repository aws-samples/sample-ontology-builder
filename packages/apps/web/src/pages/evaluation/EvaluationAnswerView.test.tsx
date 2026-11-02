import { act, render, screen } from '@testing-library/react';
import { expect, test } from 'vitest';
import i18n from '../../i18n';
import type { EvaluationAnswer } from '../../lib/evaluations';
import { EvaluationAnswerView } from './EvaluationAnswerView';

test('shows missing requested explanation beside a correct numerical check', () => {
  render(
    <EvaluationAnswerView
      label="이후"
      answer={{
        status: 'answered',
        verdict: 'unverified',
        passed_by: '',
        clarification: null,
        diagnostic_ref: '',
        engine: 'agent',
        message: '',
        sql: '',
        row_lower_bound: 1,
        truncated: false,
        elapsed_ms: 1,
        billed_bytes: 0,
        reference_bytes: 0,
        turns: 1,
        error: '',
        result_digest: '',
        exact_result_digest: '',
        evidence_mode: 'base',
        answer_path: 'agent',
        documents: [],
        columns: ['devices'],
        rows: [['291']],
        checks: [{ kind: 'number', required: true, verdict: 'passed', reason: '' }],
        coverage: {
          state: 'partial',
          requirements: [
            {
              requested: '서비스별 Failed 의미',
              status: 'missing',
              reason: '설명 항목이 빠졌습니다.',
            },
          ],
        },
      }}
    />,
  );
  expect(screen.getByText('291')).toBeInTheDocument();
  expect(screen.getByText('요청 항목 충족 검토')).toBeInTheDocument();
  expect(screen.getByText(/서비스별 Failed 의미/)).toBeInTheDocument();
  expect(screen.getByText('설명 항목이 빠졌습니다.')).toBeInTheDocument();
});

test('saved evaluation errors follow the UI language while answer evidence stays verbatim', async () => {
  const original = '원문에 기록된 한국어 설명';
  const answer = {
    status: 'failed',
    verdict: 'unverified',
    error: '[job.deadline_passed] 작업 제한 시간이 지났습니다.',
    message: original,
    clarification: {
      verdict: 'unverified',
      reason: '[job.start_failed] 작업을 시작하지 못했습니다.',
    },
    checks: [
      {
        kind: 'number',
        required: true,
        verdict: 'unverified',
        reason: '[source.out_of_scope] 볼 수 없는 범위입니다.',
      },
    ],
  } as unknown as EvaluationAnswer;
  try {
    await i18n.changeLanguage('en');
    render(<EvaluationAnswerView label="After" answer={answer} />);
    expect(screen.getByText(i18n.t('common:job.deadlinePassed'))).toBeInTheDocument();
    expect(screen.queryByText(answer.error)).not.toBeInTheDocument();
    expect(screen.getByText(original)).toBeInTheDocument();
    expect(screen.getByText(i18n.t('common:job.startFailed'))).toBeInTheDocument();
    expect(screen.getByText(i18n.t('common:job.outOfScope'))).toBeInTheDocument();
    await act(() => i18n.changeLanguage('ja'));
    expect(screen.getByText(i18n.t('common:job.deadlinePassed'))).toBeInTheDocument();
    expect(screen.getByText(original)).toBeInTheDocument();
    expect(screen.getByText(i18n.t('common:job.startFailed'))).toBeInTheDocument();
    expect(screen.getByText(i18n.t('common:job.outOfScope'))).toBeInTheDocument();
  } finally {
    await act(() => i18n.changeLanguage('ko'));
  }
});
