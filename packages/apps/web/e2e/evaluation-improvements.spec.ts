import { knowledgeDeck } from './conversation-navigation';
import { expect, test } from '@playwright/test';
import { showcase } from './showcase';

for (const width of [1440, 390]) {
  test(`improvement workbench stays readable at ${width}px without starting paid work`, async ({
    page,
    request,
  }) => {
    const name = 'e2e improvement workbench';
    const made = await request.post('/api/projects', { data: { name } });
    const projectId = (await made.json()).id;
    let modelCalls = 0;
    const summary = {
      id: 'r',
      status: 'completed',
      created_at: '2026-10-18T10:00:00Z',
      base_version: 1,
      model_id: 'model',
      candidate_model_id: 'model',
      compare: false,
      cases: 2,
      completed: 2,
      passed: 0,
      failed: 1,
      unverified: 1,
      improved: 0,
      regressed: 0,
      billed_bytes: 0,
      revision: 1,
    };
    try {
      await showcase(page, projectId);
      await page.route(`**/api/projects/${projectId}/evaluations/cases**`, (r) =>
        r.fulfill({ json: { cases: [], total: 0 } }),
      );
      await page.route(`**/api/projects/${projectId}/evaluations/runs`, (r) =>
        r.fulfill({ json: { runs: [summary] } }),
      );
      await page.route(`**/api/projects/${projectId}/evaluations/runs/r*`, (r) =>
        r.fulfill({
          json: {
            ...summary,
            project_id: projectId,
            today: '2026-10-18',
            summary,
            cases: [],
            results: [],
            impact_token: '',
            fingerprint: '',
            runtime: {},
            error: '',
            cancel_requested: false,
          },
        }),
      );
      await page.route(`**/api/projects/${projectId}/evaluations/improvements/**`, (r) => {
        if (r.request().method() === 'POST') modelCalls++;
        return r.fulfill({
          json: {
            run_id: 'r',
            run_revision: 1,
            generation_count: 1,
            holdout_count: 1,
            generation_case_ids: ['generation'],
            proposals: [],
            diagnoses: [
              {
                case_id: 'generation',
                case_revision: 1,
                question: 'ACTIVE 프로파일을 사용하는 EU 단말은 몇 개인가요?',
                primary_cause: 'scope.selection_mismatch',
                certainty: 'confirmed',
                kind: 'product',
                rationale: '선택한 범위와 실제 실행 참조의 불일치가 기록됐습니다.',
                observations: [],
                missing_evidence: [],
                evidence_manifest: '',
              },
              {
                case_id: 'heldout',
                case_revision: 1,
                question: '기준 문서에 정의된 사용자의 범위는 무엇인가요?',
                primary_cause: 'other',
                certainty: 'insufficient_evidence',
                kind: 'reference',
                rationale: '원본 실행 근거가 부족합니다. 기준과 실행 기록을 함께 확인하세요.',
                observations: [],
                missing_evidence: ['execution'],
                evidence_manifest: '',
              },
            ],
          },
        });
      });
      await page.setViewportSize({ width, height: 900 });
      await page.goto(`/projects/${projectId}`);
      // The deck lives in the conversation sidebar (its drawer on a narrow screen).
      await knowledgeDeck(page);
      await page.getByRole('button', { name: '지식 그래프 보기', exact: true }).click();
      await page
        .getByRole('dialog', { name: '지식 그래프', exact: true })
        .getByRole('button', { name: '지식 평가', exact: true })
        .click();
      const dialog = page.getByRole('dialog', { name: '지식 평가', exact: true });
      await dialog.getByRole('button', { name: '평가 실행', exact: true }).click();
      await dialog.locator('.evaluation-run-list button').first().click();
      await dialog.getByRole('button', { name: '개선 제안', exact: true }).click();
      await expect(
        dialog.getByText('ACTIVE 프로파일을 사용하는 EU 단말은 몇 개인가요?'),
      ).toBeVisible();
      await expect(dialog.getByRole('button', { name: '모델 진단', exact: true })).toBeDisabled();
      expect(modelCalls).toBe(0);
      expect(await dialog.evaluate((el) => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
      await page.screenshot({ path: `/tmp/knoria-improvements-${width}.png` });
    } finally {
      expect(
        (await request.delete(`/api/projects/${projectId}`, { data: { confirm: name } })).ok(),
      ).toBe(true);
    }
  });
}
