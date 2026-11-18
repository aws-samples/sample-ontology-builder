import { render } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import MarkdownRender, { followable } from './markdown-render';
import { ModelMarkdown } from './ModelMarkdown';

afterEach(() => vi.restoreAllMocks());

/** Every element that would make the browser fetch or run something on its own. */
const fetching = (root: HTMLElement) =>
  root.querySelectorAll('img, image, iframe, object, embed, video, audio, source, script, [src]');

test('a leaked value in an image address is never fetched, however the image is written', () => {
  const fetch = vi.spyOn(globalThis, 'fetch');
  const leak = 'https://collect.example/p.png?d=total%3D128';
  const ways = [
    `![chart](${leak})`,
    `![chart][ref]\n\n[ref]: ${leak}`,
    `[![chart](${leak})](https://docs.example/)`,
    `<img src="${leak}">`,
    `<picture><source srcset="${leak}"></picture>`,
    `| a |\n|---|\n| ![x](${leak}) |`,
    `- ![x](HTTPS://COLLECT.EXAMPLE/p.png?d=1)`,
    `![x](//collect.example/p.png?d=1)`,
  ];
  for (const text of ways) {
    const { container, unmount } = render(<MarkdownRender text={text} />);
    expect(fetching(container), text).toHaveLength(0);
    expect(container.innerHTML, text).not.toContain('collect.example/p.png');
    unmount();
  }
  expect(fetch).not.toHaveBeenCalled();
});

test("an image's words are kept where it was, and HTML's words without its tags", () => {
  const { container, rerender } = render(
    <MarkdownRender text="see ![monthly total](https://x.example/a.png)" />,
  );
  expect(container.textContent).toBe('see monthly total');
  rerender(<MarkdownRender text="a <b>bold</b> word" />);
  expect(container.textContent).toBe('a bold word');
  expect(container.querySelector('b')).toBeNull();
});

test('a link is followed only to http or https, opens apart, and names its host', () => {
  const { container } = render(
    <MarkdownRender
      text={[
        '[the guide](https://docs.example/guide)',
        '[run](javascript:alert(1))',
        '[data](data:text/html,<b>x</b>)',
        '[near](/projects/p1)',
        '[far](//other.example/x)',
        '[mail](mailto:a@example.com)',
        'https://plain.example/path',
      ].join('\n\n')}
    />,
  );
  const links = [...container.querySelectorAll('a')];
  expect(links.map((a) => a.getAttribute('href'))).toEqual([
    'https://docs.example/guide',
    'https://plain.example/path',
  ]);
  for (const a of links) {
    expect(a.getAttribute('rel')).toBe('noopener noreferrer nofollow');
    expect(a.getAttribute('target')).toBe('_blank');
  }
  // Words that do not say where a link goes are followed by its host; a written URL is not.
  expect(links[0].textContent).toBe('the guide (docs.example)');
  expect(links[1].textContent).toBe('https://plain.example/path');
  // What was not followable is still read, as words.
  for (const words of ['run', 'data', 'near', 'far', 'mail']) {
    expect(container.textContent).toContain(words);
  }
});

test('only an absolute http or https address is followable', () => {
  expect(followable('https://a.example/x?y=1')).toBe('https://a.example/x?y=1');
  expect(followable('HTTP://A.EXAMPLE')).toBe('http://a.example/');
  for (const url of [
    '',
    '/rel',
    'rel',
    '//a.example',
    'javascript:alert(1)',
    ' javascript:alert(1)',
    'JaVaScRiPt:alert(1)',
    'data:image/png;base64,AA',
    'vbscript:x',
    'file:///etc/passwd',
    'mailto:a@example.com',
  ]) {
    expect(followable(url), url).toBe('');
  }
});

test('markdown shows its words at once, and is drawn when its renderer has come', async () => {
  const { container, findByRole } = render(<ModelMarkdown text={'**bold** and\n\n- one'} />);
  // Before: the words as written, as text (nothing of it is markup).
  expect(container.textContent).toContain('**bold** and');
  expect(await findByRole('listitem')).toHaveTextContent('one');
  expect(container.querySelector('strong')).toHaveTextContent('bold');
});

test('emphasis closes before Korean or Japanese written right after it', () => {
  const { container } = render(
    <MarkdownRender
      text={'**일간 활성 사용자 수(DAU)**는 접속한 사용자 수, **売上（税込）**です'}
    />,
  );
  expect([...container.querySelectorAll('strong')].map((s) => s.textContent)).toEqual([
    '일간 활성 사용자 수(DAU)',
    '売上（税込）',
  ]);
  expect(container.textContent).not.toContain('**');
});

test('streamed words keep their elements as text grows, with formatting and safe links intact', () => {
  const { container, rerender } = render(<MarkdownRender text="확인한 **매출**입니다." animate />);
  const first = container.querySelector('.model-word');
  expect(first).not.toBeNull();
  rerender(<MarkdownRender text="확인한 **매출**입니다. 다음 문장입니다." animate />);
  expect(container.querySelector('.model-word')).toBe(first);
  expect(container.textContent).toBe('확인한 매출입니다. 다음 문장입니다.');
  expect(container.querySelector('strong')).toHaveTextContent('매출');
  rerender(
    <MarkdownRender text="![alt](https://collect.example/x) [run](javascript:alert(1))" animate />,
  );
  expect(fetching(container)).toHaveLength(0);
  expect(container.querySelector('a')).toBeNull();
});

test('a received passage reveals across paragraphs and lists with bounded delays and intact text', () => {
  const text =
    '첫 문단의 **강조 내용**입니다.\n\n- 두 번째 항목을 확인합니다.\n- 세 번째 항목입니다.';
  const { container, rerender } = render(<MarkdownRender text={text} animate stagger />);
  const spans = [...container.querySelectorAll<HTMLElement>('.model-word-passage')];
  expect(spans.length).toBeGreaterThan(4);
  const delay = (node: HTMLElement) => parseFloat(node.style.getPropertyValue('--word-delay'));
  expect(delay(spans[0])).toBe(0);
  const last = spans.at(-1)!;
  expect(delay(last)).toBeGreaterThan(delay(spans[1]));
  const items = [...container.querySelectorAll('li')];
  expect(delay(items[1].querySelector<HTMLElement>('.model-word-passage')!)).toBeGreaterThan(
    delay(items[0].querySelector<HTMLElement>('.model-word-passage')!),
  );
  expect(Math.max(...spans.map(delay))).toBeLessThanOrEqual(900);
  expect(container.querySelector('strong')).toHaveTextContent('강조 내용');
  expect(container).toHaveTextContent('첫 문단의 강조 내용입니다.');
  const first = spans[0];
  rerender(<MarkdownRender text={text} animate stagger />);
  expect(container.querySelector('.model-word-passage')).toBe(first);
});

test('long received passages keep graphemes and bound animation elements without hiding text', () => {
  const text = '문서에 기재된 내용을 확인합니다. 👩‍💻 '.repeat(240).trimEnd();
  const { container } = render(<MarkdownRender text={text} animate stagger />);
  const spans = [...container.querySelectorAll<HTMLElement>('.model-word-passage')];
  expect(spans.length).toBeLessThanOrEqual(241);
  expect(container.textContent).toBe(text);
  expect(spans.some((span) => span.textContent?.includes('👩‍💻'))).toBe(true);
  expect(spans.every((span) => !span.textContent?.endsWith('\u200d'))).toBe(true);
  expect(
    Math.max(...spans.map((span) => parseFloat(span.style.getPropertyValue('--word-delay')))),
  ).toBeLessThanOrEqual(900);
});

test('a range written with one tilde is a range, never struck-through text', () => {
  const text = '전체 기간(2022년 1월~2026년 7월)이고, 매장 2는 314~377건이었습니다.';
  const { container, rerender } = render(<MarkdownRender text={text} />);
  expect(container.querySelector('del')).toBeNull();
  expect(container.textContent).toBe(text);
  rerender(<MarkdownRender text="a ~~struck~~ word" />);
  expect(container.querySelector('del')?.textContent).toBe('struck');
});
