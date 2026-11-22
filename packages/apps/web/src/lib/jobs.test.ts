import { expect, test } from 'vitest';
import { jobError } from './jobs';

test('a coded error is said in the reader language, an unknown code by its own words', () => {
  expect(jobError('job.deadline_passed')).toBe(
    '제한 시간 안에 끝나지 않아 중단된 것으로 봅니다. 다시 시도해 주세요.',
  );
  // A table outside a member's scope is not said to be missing: it is out of reach.
  expect(jobError('[source.out_of_scope] Table shop.orders does not exist')).toBe(
    '읽을 수 있는 범위 밖의 테이블입니다.',
  );
  expect(jobError('[scope.policy_too_large] 2048자를 넘는 정책')).toMatch(/너무 잘게/);
  expect(jobError('[scope.something_new] 새 거절의 말')).toBe('새 거절의 말');
  // A recording not analyzed: why, in the reader's words (its failure's reason is its own).
  expect(jobError('[document.transcription_off] 이 프로젝트는 …')).toMatch(
    /소유자가 프로젝트 설정/,
  );
  expect(jobError('[document.transcription_failed] 받아쓰기를 하지 못했습니다: bad')).toBe(
    '받아쓰기를 하지 못했습니다: bad',
  );
  // Words that only begin with brackets are the job's own.
  expect(jobError('[주의] 원래 메시지')).toBe('[주의] 원래 메시지');
  expect(jobError('Athena timed out')).toBe('Athena timed out');
  expect(jobError('')).toBe('');
});

test('stored agent failures follow the current language without masking unknown diagnostics', async () => {
  const { default: i18n } = await import('../i18n');
  const { default: ko } = await import('../i18n/locales/ko/common');
  const { default: en } = await import('../i18n/locales/en/common');
  const { default: ja } = await import('../i18n/locales/ja/common');
  try {
    for (const [language, messages] of [
      ['en', en],
      ['ja', ja],
      ['ko', ko],
    ] as const) {
      await i18n.changeLanguage(language);
      for (const key of Object.keys(ko.agentError) as (keyof typeof ko.agentError)[]) {
        expect(jobError(ko.agentError[key])).toBe(messages.agentError[key]);
      }
      expect(jobError('Upstream request timed out: request-123')).toBe(
        'Upstream request timed out: request-123',
      );
      expect(jobError('새로운 오류 진단')).toBe('새로운 오류 진단');
    }
  } finally {
    await i18n.changeLanguage('ko');
  }
});

test("a coded failure with its details is said in the reader's language, the details kept", async () => {
  const { default: i18n } = await import('../i18n');
  await i18n.changeLanguage('en');
  try {
    expect(
      jobError(
        '[context.too_large] direct: 질문에 싣는 지식이 약 210,000 토큰으로 한도 200,000 토큰을 넘어 이 경로로 묻지 않았습니다.',
      ),
    ).toBe(
      'direct: the knowledge sent with the question, about 210,000 tokens, is past the limit of 200,000 tokens, so this path was not asked.',
    );
    expect(
      jobError('[document.too_many_pages] 쪽이 너무 많습니다(812쪽). 최대 500쪽까지 분석합니다.'),
    ).toBe('It has too many pages (812). Up to 500 pages are analyzed.');
    expect(jobError('[document.transcription_failed] 받아쓰기를 하지 못했습니다: bad')).toBe(
      'It could not be transcribed: bad',
    );
  } finally {
    await i18n.changeLanguage('ko');
  }
});
