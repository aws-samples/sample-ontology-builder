import i18n from '../i18n';
import ko from '../i18n/locales/ko/server';
import en from '../i18n/locales/en/server';
import ja from '../i18n/locales/ja/server';
import { ApiError, errorMessage, request } from './api';
import { jobError } from './jobs';
import { sayNote } from './notes';
import { serverMessage } from './server-messages';

afterEach(async () => {
  vi.unstubAllGlobals();
  await i18n.changeLanguage('ko');
});

test('every known host message has translations preserving its parameters', () => {
  const parameters = (text: string) => [...text.matchAll(/\{\{(\w+)\}\}/g)].map((m) => m[1]).sort();
  for (const translations of [en, ja]) {
    expect(Object.keys(translations).sort()).toEqual(Object.keys(ko).sort());
    for (const key of Object.keys(ko) as (keyof typeof ko)[]) {
      expect(translations[key].trim(), key).not.toBe('');
      expect(parameters(translations[key]), key).toEqual(parameters(ko[key]));
    }
  }
});

test('stored host errors follow the reader language without changing unknown diagnostics', async () => {
  const source = '프로젝트를 찾을 수 없습니다.';
  for (const [language, translations] of [
    ['en', en],
    ['ja', ja],
    ['ko', ko],
  ] as const) {
    await i18n.changeLanguage(language);
    expect(jobError(source)).toBe(translations[source]);
    expect(errorMessage({ code: 'project.not_found', message: source })).toBe(translations[source]);
    expect(errorMessage([{ msg: `Value error, ${source}` }])).toBe(translations[source]);
    expect(serverMessage('문서 원문: 프로젝트를 찾을 수 없습니다.')).toBeUndefined();
    expect(jobError('외부 서버 진단: request-123')).toBe('외부 서버 진단: request-123');
  }
});

test('named service errors follow the reader language', async () => {
  for (const [language, translations] of [
    ['ko', ko],
    ['en', en],
    ['ja', ja],
  ] as const) {
    await i18n.changeLanguage(language);
    for (const source of [
      '조회 결과의 순서를 확인하지 못해 답을 확정하지 못했습니다.',
      '평가 작업을 시작하지 못했습니다.',
      '이 답이 읽은 데이터를 지금 권한으로는 볼 수 없습니다.',
      '권한 범위가 변경되었습니다. 다시 시도해 주세요.',
    ] as const) {
      expect(errorMessage(source)).toBe(translations[source]);
      expect(jobError(source)).toBe(translations[source]);
    }
  }
});

test('the row-selection note is localized without claiming more rows or user approval', async () => {
  const note = {
    code: 'answer.selection_uncounted',
    params: {},
    text: '행 선택 범위가 지정된 결과이며, 전체 건수는 별도로 확인하지 않았습니다.',
  };
  for (const [language, expected] of [
    ['ko', note.text],
    ['en', 'A row selection was applied. The overall row count has not been checked separately.'],
    ['ja', '行の選択範囲が指定された結果です。全体の行数は別途確認していません。'],
  ] as const) {
    await i18n.changeLanguage(language);
    expect(sayNote(i18n.getFixedT(language, 'notes'), note)).toBe(expected);
  }
});

test('parameterized limits and source warnings preserve numbers and source names', async () => {
  await i18n.changeLanguage('en');
  expect(errorMessage('파일이 너무 큽니다. 최대 200MB까지 올릴 수 있습니다.')).toBe(
    'The file is too large. The maximum upload size is 200 MB.',
  );
  expect(
    jobError(
      '동시에 실행할 수 있는 질문은 사용자당 3개입니다. 진행 중인 질문과 분할 작업이 끝난 뒤 다시 요청하세요.',
    ),
  ).toContain('up to 3 questions');
  const name = '원문_{{literal}}.pdf';
  expect(jobError(`${name}: 원문 일부만 읽었습니다. 남은 부분은 파일을 나누어 추가하세요.`)).toBe(
    `${name}: Only part of the source was read. Split the file and add the remaining parts.`,
  );
  expect(jobError('SQL을 해석하지 못했습니다: unexpected token 한국어_컬럼')).toBe(
    'The SQL could not be parsed: unexpected token 한국어_컬럼',
  );
  expect(jobError('쿼리 실행 실패: request-123 timed out')).toBe(
    'Query execution failed: request-123 timed out',
  );
  await i18n.changeLanguage('ja');
  expect(errorMessage('파일이 너무 큽니다. 최대 200MB까지 올릴 수 있습니다.')).toBe(
    'ファイルが大きすぎます。アップロードの上限は200 MBです。',
  );
});

test('stored typed exceptions translate only a recognized host message', async () => {
  const source = '이 실행에는 되묻기를 판정할 모델이 연결되지 않았습니다.';
  for (const [language, translations] of [
    ['en', en],
    ['ja', ja],
  ] as const) {
    await i18n.changeLanguage(language);
    expect(jobError(`ValueError: ${source}`)).toBe(`ValueError: ${translations[source]}`);
    expect(jobError('ValueError: 소스 진단 request-123')).toBe('ValueError: 소스 진단 request-123');
  }
});

test('nested host phrases are translated while inserted names stay unchanged', async () => {
  for (const language of ['en', 'ja']) {
    await i18n.changeLanguage(language);
    for (const busy of [
      "'guide.pdf' 파일을 가져오는 중입니다.",
      "'guide.pdf' 분석이 진행 중입니다.",
      "문서 'guide.pdf'을(를) 분석하는 중입니다.",
      "자료 묶음 'guide.pdf'을(를) 처리하는 중입니다.",
    ]) {
      const text = jobError(`${busy} 끝난 뒤에 지워 주세요.`);
      expect(text).toContain('guide.pdf');
      expect(text).not.toMatch(/[가-힣]/);
    }
    for (const base of ['v3에서', '기준을 알 수 없이']) {
      const text = jobError(
        `후보 v4은(는) ${base} 만들어졌고, 그 뒤 지금 지식 v5이 적용되었습니다. 그 사이의 변경이 후보에 없어 적용하지 않습니다. 분석을 다시 실행해 지금 지식 위에 새 후보를 만들거나 이 후보를 버리세요.`,
      );
      expect(text).toContain('v4');
      expect(text).toContain('v5');
      expect(text).not.toMatch(/[가-힣]/);
    }
    const files = jobError(
      '올라오지 않은 파일이 있습니다: one.pdf, two.pdf 외 6개. 폴더를 다시 올려 주세요.',
    );
    expect(files).toContain('one.pdf, two.pdf');
    expect(files).toContain('6');
    expect(files).not.toMatch(/[가-힣]/);
  }
});

test('a retained API error changes language without another request', async () => {
  const detail = {
    code: 'knowledge.evidence_moved',
    message: '원문이 바뀌었습니다. 다시 검토하세요.',
  };
  const fetch = vi.fn(async () => Response.json({ detail }, { status: 409 }));
  vi.stubGlobal('fetch', fetch);
  const error = await request('/projects/p/changes').catch((reason: unknown) => reason);
  expect(error).toBeInstanceOf(ApiError);
  for (const [language, translations] of [
    ['en', en],
    ['ja', ja],
    ['ko', ko],
  ] as const) {
    await i18n.changeLanguage(language);
    expect((error as ApiError).message).toBe(translations[detail.message as keyof typeof ko]);
  }
  expect(fetch).toHaveBeenCalledTimes(1);
});

test('structured API fields still use their specific translation', async () => {
  await i18n.changeLanguage('en');
  expect(
    errorMessage({
      code: 'knowledge.base_moved',
      message: '검토한 뒤 지식이 바뀌었습니다. 다시 확인하세요.',
      base_version: 3,
      active_version: 5,
    }),
  ).toContain('v3');
  expect(
    errorMessage({
      code: 'knowledge.base_moved',
      base_version: 3,
      active_version: 5,
    }),
  ).toContain('v5');
});

test("a message wrapped by another host message is said in the reader's language", async () => {
  await i18n.changeLanguage('en');
  // An edit's refusal numbered by its change (edit.apply_changes), and that under the
  // change set's title (api/knowledge_changes): the inner words with their code.
  expect(serverMessage('변경 2: 이미 있는 지표 orders.revenue')).toBe(
    'Change 2: Metric orders.revenue already exists',
  );
  expect(jobError('주문 정리: 변경 1: [join.column] 없는 컬럼입니다: a.x → b.y')).toBe(
    '주문 정리: Change 1: Column does not exist: a.x → b.y',
  );
  expect(jobError('ValueError: 프로젝트를 찾을 수 없습니다.')).toBe(
    'ValueError: The project could not be found.',
  );
  expect(jobError('실행 실패: Ontop의 SQL이 매핑에 없는 t1을(를) 읽습니다.')).toBe(
    "Execution failed: Ontop's SQL reads t1, which is not in the mapping.",
  );
  // Unknown words inside stay as written; a wrapper's names and diagnostics are not read.
  expect(serverMessage('변경 3: 새 오류')).toBe('Change 3: 새 오류');
  expect(serverMessage('실행 실패: Athena timed out')).toBe('Execution failed: Athena timed out');
  expect(jobError('주문 정리: 새 오류')).toBe('주문 정리: 새 오류');
});
