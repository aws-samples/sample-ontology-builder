import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import userEvent from '@testing-library/user-event';
import { SourceText } from './SourceText';

const text =
  '# 공지\n\n- 결제 한도는 **월 50만원**\n\n| 등급 | 혜택 |\n|---|---|\n| VIP | 할인 |\n본문 첫 줄\n둘째 줄';

describe('SourceText', () => {
  it('renders Markdown emphasis, lists and code in an unannotated source', async () => {
    const { container } = render(
      <SourceText
        text={
          '# 용어 안내\n\n- **신규 유저(NRU)**: 가입한 유저\n- *환불* 금액\n\n`COUNT(*)`\n\n| 코드 | 값 |\n|---|---|\n| A | 1 |'
        }
        plain={false}
        marks={[]}
        onPick={() => undefined}
      />,
    );
    expect(await screen.findByRole('heading', { name: '용어 안내' })).toBeInTheDocument();
    expect(screen.getAllByRole('listitem')).toHaveLength(2);
    expect(container.querySelector('strong')).toHaveTextContent('신규 유저(NRU)');
    expect(container.querySelector('em')).toHaveTextContent('환불');
    expect(container.querySelector('code')).toHaveTextContent('COUNT(*)');
    expect(screen.getByRole('cell', { name: 'A' })).toBeInTheDocument();
    expect(container).not.toHaveTextContent('**');
  });

  it('keeps Markdown syntax literal in plain text', () => {
    const { container } = render(
      <SourceText text="**literal**" plain marks={[]} onPick={() => undefined} />,
    );
    expect(container).toHaveTextContent('**literal**');
    expect(container.querySelector('strong')).toBeNull();
  });

  it('marks the evidence inside a table cell', async () => {
    const start = text.indexOf('VIP');
    render(
      <SourceText
        text={text}
        plain={false}
        marks={[
          {
            evidence: { segment: 0, start, end: start + 3, quote: 'VIP', box: null },
            id: 'entity:vip',
            active: true,
          },
        ]}
        onPick={() => undefined}
      />,
    );
    expect(
      (await screen.findByRole('cell', { name: 'VIP' })).querySelector('mark')?.textContent,
    ).toBe('VIP');
    expect(screen.getByRole('heading', { name: '공지' })).toBeTruthy();
  });

  it('marks evidence on the same rendering: numbered lists keep their numbers, emphasis its form', async () => {
    const source = '1. 결제 한도는 **월 50만원**이다\n2. 환불은 3일 안에';
    const start = source.indexOf('50만원');
    const picked: string[] = [];
    const { container } = render(
      <SourceText
        text={source}
        plain={false}
        marks={[
          {
            evidence: { segment: 0, start, end: start + 4, quote: '50만원', box: null },
            id: 'statement:s1',
            active: true,
          },
        ]}
        onPick={(id) => picked.push(id)}
      />,
    );
    const mark = await screen.findByRole('button', { name: '50만원' });
    expect(mark.tagName).toBe('MARK');
    expect(mark.closest('strong')).not.toBeNull(); // inside its emphasis, asterisks gone
    expect(container.querySelector('ol')?.children).toHaveLength(2);
    expect(container).not.toHaveTextContent('**');
    mark.focus();
    await userEvent.keyboard('{Enter}');
    expect(picked).toEqual(['statement:s1']);
  });
});
