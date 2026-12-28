import { render, screen, within } from '@testing-library/react';
import { revealWords } from '../../lib/reveal-words';
import { AskedWords } from './AskedWords';

const asked =
  '"위험 지수"는 어떻게 계산하나요? 정한 문서가 없습니다.\n1. 매장 ID: 등록 번호로 읽겠습니다. 맞나요?\n2. 낼 표: 매장마다 한 줄이고 10줄만 냅니다. 맞나요?';

test('the points of a question back are a list, its words and numbers as written', () => {
  const { container } = render(<AskedWords text={asked} />);
  expect(container.textContent).toBe(asked);
  const points = within(screen.getByRole('list')).getAllByRole('listitem');
  expect(points.map((point) => point.textContent!.trim())).toEqual([
    '1. 매장 ID: 등록 번호로 읽겠습니다. 맞나요?',
    '2. 낼 표: 매장마다 한 줄이고 10줄만 냅니다. 맞나요?',
  ]);
});

test('arriving now, every word comes in the group it has in the whole question', () => {
  const { container } = render(<AskedWords text={asked} live />);
  expect(container.textContent).toBe(asked);
  const drawn = [...container.querySelectorAll<HTMLElement>('.reveal-word')];
  expect(drawn.map((word) => word.textContent!.trim())).toEqual(
    revealWords(asked).map((word) => word.word),
  );
  expect(drawn.map((word) => Number(word.style.getPropertyValue('--group')))).toEqual(
    revealWords(asked).map((word) => word.group),
  );
});

test('nothing is lost where a number has no space after it', () => {
  const written =
    '「離反指数」とは何ですか?\n１．店舗ID: 登録番号と読みます。\n２．並び順: 高い順にします。';
  for (const live of [false, true]) {
    const { container, unmount } = render(<AskedWords text={written} live={live} />);
    expect(container.textContent).toBe(written);
    expect(screen.getAllByRole('listitem').map((point) => point.textContent!.trim())).toEqual([
      '１．店舗ID: 登録番号と読みます。',
      '２．並び順: 高い順にします。',
    ]);
    unmount();
  }
});

test('a question without points is its words alone', () => {
  const { container } = render(<AskedWords text={'조회할 회사 범위를\n선택해 주세요.'} />);
  expect(screen.queryByRole('list')).toBeNull();
  expect(container.textContent).toBe('조회할 회사 범위를\n선택해 주세요.');
});
