import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { blocks, SourceText, type Span } from './SourceText';

const text =
  '# 공지\n\n- 결제 한도는 **월 50만원**\n\n| 등급 | 혜택 |\n|---|---|\n| VIP | 할인 |\n본문 첫 줄\n둘째 줄';

describe('blocks', () => {
  it('keeps where every rendered word sits in the text', () => {
    const spans: Span[] = blocks(text, false).flatMap((b) =>
      b.kind === 'table' ? b.rows.flat() : b.kind === 'paragraph' ? b.lines : [b.span],
    );
    for (const span of spans) {
      expect(text.slice(span.start, span.start + span.text.length)).toBe(span.text);
    }
    expect(blocks(text, false).map((b) => b.kind)).toEqual([
      'heading',
      'item',
      'table',
      'paragraph',
    ]);
  });

  it('reads plain text as it is', () => {
    expect(blocks('# not a heading', true)).toEqual([
      { kind: 'paragraph', lines: [{ start: 0, text: '# not a heading' }] },
    ]);
  });
});

describe('SourceText', () => {
  it('marks the evidence inside a table cell', () => {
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
    expect(screen.getByRole('cell', { name: 'VIP' }).querySelector('mark')?.textContent).toBe(
      'VIP',
    );
    expect(screen.getByRole('heading', { name: '공지' })).toBeTruthy();
  });
});
