import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, test, vi } from 'vitest';
import { projectGraphApi, type DocumentConnections as Read } from '../../lib/project-graph';
import { DocumentConnections } from './DocumentConnections';

const node = (id: string, label: string, kind = 'entity') => ({ id, kind, label });
const read: Read = {
  basis: { manifest: 'm', knowledge_version: 1 },
  document: { id: 'a', node: 'doc:a' },
  data: [
    {
      ...node('row', '계정 123456789'),
      description: '',
      via: [
        {
          own: node('a:1', '123456789'),
          relation: 'entity_identity',
          judgment: 'confirmed',
          basis: 'code',
          evidence: { segment: 0, quote: 'Account number: 123456789' },
        },
      ],
      documents: ['b'],
    },
  ],
  metrics: [
    {
      word: '활성 사용자',
      meaning: '최근 7일 접속',
      quote: '최근 7일 접속',
      compared: [
        {
          metric: 'm1',
          label: '활성 사용자 수',
          verdict: 'different',
          reason: '문서는 기간을 7일로 둡니다',
        },
      ],
      terms: [],
      status: 'open',
      case_state: 'open',
    },
  ],
  documents: [
    {
      document_id: 'b',
      name: 'b.pdf',
      node: 'doc:b',
      differs: true,
      reasons: [
        {
          kind: 'term',
          own: { ...node('a:t', '활성 사용자', 'statement'), text: '최근 7일 접속' },
          other: [{ ...node('b:t', '활성 사용자', 'statement'), text: '최근 30일 결제' }],
          wording: 'different',
        },
        { kind: 'shared_data', data: node('row', '계정 123456789'), other: [node('b:1', 'x')] },
      ],
    },
    {
      document_id: 'c',
      name: 'c.pdf',
      node: 'doc:c',
      differs: false,
      reasons: [
        {
          kind: 'namesake',
          own: node('a:team', '라이브운영팀'),
          other: [node('c:team', '라이브운영팀')],
          judgment: 'candidate',
        },
      ],
    },
  ],
};

afterEach(() => vi.restoreAllMocks());

const show = (onOpenDocument?: (id: string) => void) =>
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <DocumentConnections projectId="p" documentId="a" onOpenDocument={onOpenDocument} />
    </QueryClientProvider>,
  );

test('the documents a document is connected to, a term worded otherwise first with both wordings', async () => {
  vi.spyOn(projectGraphApi, 'documentConnections').mockResolvedValue(read);
  const open = vi.fn();
  show(open);
  const documents = await screen.findByRole('region', { name: /이어진 문서/ });
  const [first, second] = within(documents)
    .getAllByRole('listitem', { name: '' })
    .filter((item) => item.classList.contains('item'));
  expect(first).toHaveTextContent('b.pdf');
  expect(first).toHaveTextContent('정의가 다르게 적힘');
  expect(first).toHaveTextContent('최근 7일 접속');
  expect(first).toHaveTextContent('최근 30일 결제');
  expect(first).toHaveTextContent('같은 데이터: 계정 123456789');
  expect(second).toHaveTextContent('같은 이름: 라이브운영팀 · 같은 것인지 아직 모름');
  await userEvent.click(screen.getByRole('button', { name: 'b.pdf 열기' }));
  expect(open).toHaveBeenCalledWith('b');
  // The data its words were tied to, with those words and the others naming it.
  const data = screen.getByRole('region', { name: /이어진 데이터/ });
  expect(data).toHaveTextContent('데이터 행');
  expect(data).toHaveTextContent('이 문서의 “123456789”');
  expect(data).toHaveTextContent('Account number: 123456789');
  expect(data).toHaveTextContent('다른 문서 1건에도 나옴');
});

test('nothing connected says so', async () => {
  vi.spyOn(projectGraphApi, 'documentConnections').mockResolvedValueOnce({
    ...read,
    data: [],
    documents: [],
    metrics: [],
  });
  show();
  expect(
    await screen.findByText(/아직 이 문서와 이어진 데이터나 다른 문서가 없습니다/),
  ).toBeVisible();
});

test('documents listed only when they cannot be opened from here', async () => {
  vi.spyOn(projectGraphApi, 'documentConnections').mockResolvedValue(read);
  show();
  await screen.findByRole('region', { name: /이어진 문서/ });
  expect(screen.queryByRole('button', { name: 'b.pdf 열기' })).toBeNull();
});

test('a definition beside the data’s metric, and a meaning compared on asking', async () => {
  vi.spyOn(projectGraphApi, 'documentConnections').mockResolvedValue(read);
  const compare = vi.spyOn(projectGraphApi, 'compareMeaning').mockResolvedValue({
    meaning: { verdict: 'different', reason: '7일 접속과 30일 결제는 다릅니다.' },
  });
  show();
  const metrics = await screen.findByRole('region', { name: /지표와 비교/ });
  expect(metrics).toHaveTextContent('다르게 정의');
  expect(metrics).toHaveTextContent('활성 사용자 수');
  expect(metrics).toHaveTextContent('문서는 기간을 7일로 둡니다');
  await userEvent.click(screen.getByRole('button', { name: '뜻 비교' }));
  // The pair asked of, by its two statements.
  expect(compare).toHaveBeenCalledWith('p', 'a', {
    other: 'b',
    term: '활성 사용자',
    language: 'ko',
    own: 'a:t',
    theirs: 'b:t',
  });
  expect(await screen.findByText('7일 접속과 30일 결제는 다릅니다.')).toBeVisible();
  expect(screen.getByText('뜻이 다름')).toBeVisible();
  expect(screen.queryByRole('button', { name: '뜻 비교' })).toBeNull();
});

test('what it is connected to is said in the screen’s language where it was prepared', async () => {
  const { default: i18n } = await import('../../i18n');
  await i18n.changeLanguage('ja');
  try {
    vi.spyOn(projectGraphApi, 'documentConnections').mockResolvedValue({
      ...read,
      data: [
        {
          ...read.data[0],
          i18n: { ja: { label: 'アカウント 123456789', description: '' } },
        },
      ],
    });
    show();
    expect(await screen.findByText('アカウント 123456789')).toBeVisible();
    expect(screen.queryByText('계정 123456789')).toBeNull();
  } finally {
    await i18n.changeLanguage('ko');
  }
});

test('compared metric definitions and stored row-count reasons follow the screen language', async () => {
  const { default: i18n } = await import('../../i18n');
  await i18n.changeLanguage('en');
  try {
    vi.spyOn(projectGraphApi, 'documentConnections').mockResolvedValue({
      ...read,
      metrics: [
        {
          ...read.metrics[0],
          word: '매출',
          meaning: 'Revenue는 결제 금액입니다',
          i18n: { en: { label: 'Revenue', description: 'Revenue is the payment amount.' } },
          compared: [
            {
              metric: 'm1',
              label: '총 결제 금액',
              verdict: 'equivalent',
              reason: '같은 행 수를 셉니다',
              i18n: { en: { label: 'Total payment amount', description: '' } },
            },
          ],
        },
      ],
    });
    show();
    const panel = await screen.findByRole('region', { name: /Compared with metrics/ });
    expect(panel).toHaveTextContent('Revenue is the payment amount.');
    expect(panel).toHaveTextContent('Total payment amount');
    expect(panel).toHaveTextContent('Both definitions count the same rows');
    expect(panel).not.toHaveTextContent('결제 금액');
  } finally {
    await i18n.changeLanguage('ko');
  }
});

test('shows calculation questions without metric comparisons or other connections', async () => {
  vi.spyOn(projectGraphApi, 'documentConnections').mockResolvedValue({
    ...read,
    metrics: [],
    documents: [],
    data: [],
    calculation_review: [
      {
        word: '시설별 평균',
        quote: '평가 점수의 평균',
        questions: [
          { kind: 'repeat_weight', subject: '평가 ID', group: '시설 ID' },
          { kind: 'missing', ask: '분모에 어느 기록을 포함하나요?' },
        ],
      },
    ],
  });
  show();
  const review = await screen.findByRole('region', { name: '계산 기준 확인' });
  expect(review).toHaveTextContent('평가 점수의 평균');
  expect(review).toHaveTextContent('같은 시설 ID에 동일한 평가 ID');
  expect(review).toHaveTextContent('분모에 어느 기록을 포함하나요?');
});

test.each([
  [
    'ko',
    '계산 기준 확인',
    "'주차 요금'의 계산이 문서의 규칙과 계산 보기에서 서로 다릅니다. 보기의 수를 규칙대로 셈하면 12.50이고, 보기에 적힌 결과는 10.00입니다. 어느 쪽이 맞나요?",
  ],
  [
    'en',
    'Calculation questions',
    "The document's rule and its worked example compute '주차 요금' differently. By the rule, the example's numbers give 12.50, while the example says 10.00. Which one is right?",
  ],
  [
    'ja',
    '計算基準の確認',
    "'주차 요금' の計算が、文書の規則と計算例とで異なります。例の数値を規則どおりに計算すると 12.50 ですが、例に書かれた結果は 10.00 です。どちらが正しいですか？",
  ],
])(
  'asks the owner which of its two figures the document means, in %s',
  async (lang, title, asks) => {
    const { default: i18n } = await import('../../i18n');
    await i18n.changeLanguage(lang);
    try {
      vi.spyOn(projectGraphApi, 'documentConnections').mockResolvedValue({
        ...read,
        metrics: [],
        documents: [],
        data: [],
        calculation_review: [
          {
            word: '주차 요금',
            quote: '4시간에 40.00을 받는다.',
            questions: [{ kind: 'example_apart', by_rule: '12.50', written: '10.00' }],
          },
        ],
      });
      show();
      const review = await screen.findByRole('region', { name: title });
      expect(within(review).getByText(asks)).toBeInTheDocument();
      expect(review).toHaveTextContent('4시간에 40.00을 받는다.');
      // The document is what settles it: nothing here is chosen for it.
      expect(within(review).queryByRole('combobox')).not.toBeInTheDocument();
      expect(within(review).queryByRole('button')).not.toBeInTheDocument();
    } finally {
      await i18n.changeLanguage('ko');
    }
  },
);

function reviewChoice(
  current: 'once' | 'each' | '',
  token: string,
  previous?: 'once' | 'each',
): Read {
  return {
    ...read,
    metrics: [],
    data: [],
    documents: [],
    calculation_review: [
      {
        word: '창고별 단가',
        quote: '창고별 상품 단가 평균',
        questions: [
          {
            kind: 'repeat_weight',
            group: '창고',
            subject: '상품',
            candidate: 'stored',
            token,
            current,
            ...(previous ? { previous } : {}),
          },
        ],
      },
    ],
  };
}

test('the owner explicitly applies, changes and withdraws a rule with the latest review token', async () => {
  const user = userEvent.setup();
  vi.spyOn(projectGraphApi, 'documentConnections')
    .mockResolvedValueOnce(reviewChoice('', 'a'))
    .mockResolvedValueOnce(reviewChoice('once', 'b'))
    .mockResolvedValueOnce(reviewChoice('each', 'c'))
    .mockResolvedValue(reviewChoice('', 'd'));
  const save = vi
    .spyOn(projectGraphApi, 'decideWeight')
    .mockImplementation(async (_p, _d, { choice }) => ({ choice }));
  show();
  const apply = () => screen.getByRole('button', { name: '프로젝트에 적용' });
  await screen.findByRole('combobox');
  expect(apply()).toBeDisabled();
  for (const [token, choice] of [
    ['a', 'once'],
    ['b', 'each'],
    ['c', 'clear'],
  ]) {
    await user.selectOptions(screen.getByRole('combobox'), choice);
    expect(apply()).toBeEnabled();
    await user.click(apply());
    expect(save).toHaveBeenLastCalledWith('p', 'a', { candidate: 'stored', token, choice });
    expect(apply()).toBeDisabled();
  }
  expect(save).toHaveBeenCalledTimes(3);
  expect(screen.queryByRole('option', { name: '기준 철회' })).not.toBeInTheDocument();
});

test('a stale review needs a fresh decision and never silently retries a write', async () => {
  const user = userEvent.setup();
  vi.spyOn(projectGraphApi, 'documentConnections')
    .mockResolvedValueOnce(reviewChoice('', 'old'))
    .mockResolvedValue(reviewChoice('each', 'new'));
  const save = vi.spyOn(projectGraphApi, 'decideWeight').mockRejectedValue(new Error('changed'));
  show();
  await user.selectOptions(await screen.findByRole('combobox'), 'once');
  await user.click(screen.getByRole('button', { name: '프로젝트에 적용' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('적용하지 못했습니다');
  await user.click(screen.getByRole('button', { name: '다시 불러오기' }));
  expect(await screen.findByText(/현재 프로젝트 기준은 연결마다 한 번/)).toBeInTheDocument();
  expect(save).toHaveBeenCalledTimes(1);
  expect(screen.getByRole('combobox')).toHaveValue('');
});

test('an inactive choice is never preselected and only a fresh confirmation applies it', async () => {
  const user = userEvent.setup();
  vi.spyOn(projectGraphApi, 'documentConnections')
    .mockResolvedValueOnce(reviewChoice('', 'renew', 'once'))
    .mockResolvedValue(reviewChoice('once', 'active'));
  const save = vi
    .spyOn(projectGraphApi, 'decideWeight')
    .mockImplementation(async (_p, _d, { choice }) => ({ choice }));
  show();
  const select = await screen.findByRole('combobox');
  expect(screen.getByText(/이전 기준인 대상별 한 번은 현재 적용되지 않습니다/)).toBeInTheDocument();
  expect(select).toHaveValue('');
  expect(screen.getByRole('option', { name: '기준 철회' })).toBeInTheDocument();
  const apply = screen.getByRole('button', { name: '프로젝트에 적용' });
  expect(apply).toBeDisabled();
  expect(save).not.toHaveBeenCalled();
  await user.selectOptions(select, 'once');
  await user.click(apply);
  expect(await screen.findByText(/현재 프로젝트 기준은 대상별 한 번/)).toBeInTheDocument();
  expect(save).toHaveBeenCalledWith('p', 'a', {
    candidate: 'stored',
    token: 'renew',
    choice: 'once',
  });
});
