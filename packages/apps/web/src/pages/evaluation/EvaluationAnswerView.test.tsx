import { render, screen } from '@testing-library/react';
import { expect, test } from 'vitest';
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
