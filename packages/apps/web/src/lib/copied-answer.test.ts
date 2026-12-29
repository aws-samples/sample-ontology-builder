import { markdownReader } from '../components/ModelMarkdown';
import i18n from '../i18n';
import { TEXT, type ColumnFormat } from './answer-columns';
import { copied, copiedCell, copiedHtml, copiedTable, copiedText, el } from './copied-answer';

const number: ColumnFormat = { kind: 'measure', numeric: true, reading: 'number', grain: null };
const percent: ColumnFormat = { ...number, reading: 'percent' };
const month: ColumnFormat = { kind: 'time', numeric: false, reading: 'number', grain: 'month' };
const day: ColumnFormat = { ...month, grain: 'day' };
const read = async (markdown: string) => (await markdownReader())(markdown);
afterEach(() => i18n.changeLanguage('ko'));

test('a reply keeps its words and lists and leaves its marks behind', async () => {
  const nodes = await read(
    '**재구매율**은 *38.4%*입니다. 1월~7월은 `shop.orders`를\n셌습니다.\n\n## 볼 것\n\n- 반품은 뺐습니다\n  1. 취소도 뺐습니다\n- ~~예전 기준~~\n\n3. 셋째\n4. 넷째',
  );
  expect(copiedText(nodes)).toBe(
    [
      '재구매율은 38.4%입니다. 1월~7월은 shop.orders를 셌습니다.',
      '볼 것',
      '• 반품은 뺐습니다\n  1. 취소도 뺐습니다\n• 예전 기준',
      '3. 셋째\n4. 넷째',
    ].join('\n\n'),
  );
  expect(copiedHtml(nodes)).toBe(
    '<p><strong>재구매율</strong>은 <em>38.4%</em>입니다. 1월~7월은 <code>shop.orders</code>를 셌습니다.</p>' +
      '<p><strong>볼 것</strong></p>' +
      '<ul><li>반품은 뺐습니다<ol><li>취소도 뺐습니다</li></ol></li><li><del>예전 기준</del></li></ul>' +
      '<ol start="3"><li>셋째</li><li>넷째</li></ol>',
  );
});

test('a break, a quote and code keep their lines; a table in a reply is cells', async () => {
  const nodes = await read(
    'first  \nsecond\n\n> said\n>\n> twice\n\n```sql\nSELECT 1\n  FROM t\n```\n\n| a | b |\n|---|--:|\n| 1 | 2 |',
  );
  expect(copiedText(nodes)).toBe(
    'first\nsecond\n\nsaid\n\ntwice\n\nSELECT 1\n  FROM t\n\na\tb\n1\t2',
  );
  expect(copiedHtml(nodes)).toContain('<p>first<br>second</p><blockquote>');
  expect(copiedHtml(nodes)).toContain('<pre><code>SELECT 1\n  FROM t\n</code></pre>');
  expect(copiedHtml(nodes)).toContain('<thead><tr><th>a</th><th>b</th></tr></thead>');
});

test('a link names where it goes in both forms; what may not be followed is only words', async () => {
  const nodes = await read(
    '[the guide](https://docs.example.com/a?b=1&c=2) [run](javascript:alert(1)) ![a map](https://example.com/x.png)',
  );
  expect(copiedText(nodes)).toBe('the guide (https://docs.example.com/a?b=1&c=2) run a map');
  expect(copiedHtml(nodes)).toBe(
    '<p><a href="https://docs.example.com/a?b=1&amp;c=2">the guide</a> (docs.example.com) run a map</p>',
  );
});

test('whatever a value, a name or a reply holds is words, never markup', async () => {
  const mean = `<script>alert('x')</script><img src=x onerror="alert(1)">`;
  const table = copiedTable({ columns: [`"${mean}`], rows: [[mean]] }, [TEXT]);
  const html = copiedHtml([el('p', [mean]), table, ...(await read(`a ${mean} b`))]);
  const page = new DOMParser().parseFromString(html, 'text/html');
  expect(page.querySelectorAll('script, img')).toHaveLength(0);
  expect(page.querySelector('td')!.textContent).toBe(mean);
  expect(page.querySelector('th')!.textContent).toBe(`"${mean}`);
  expect(page.querySelector('p')!.textContent).toBe(mean);
});

test('a table keeps the screen’s separators, percents, dates, minus signs and empty cells', () => {
  const answer = {
    columns: ['월', '매장', '매출', '증감률', '객단가'],
    rows: [
      ['2026-08-01', '성수 본점', '184203100', '0.0703', '12345.678'],
      ['2026-08-01', '값 없음', '-61500000', '-1', null],
      ['2026-07-01', '001', '0', null, '0.0457'],
    ],
  };
  const table = copiedTable(answer, [month, TEXT, number, percent, number]);
  expect(copiedText([table])).toBe(
    [
      '월\t매장\t매출\t증감률\t객단가',
      '2026년 8월\t성수 본점\t184,203,100\t7.03%\t12,345.678',
      '2026년 8월\t값 없음\t-61,500,000\t-100%\t-',
      '2026년 7월\t001\t0\t-\t0.0457',
    ].join('\n'),
  );
  const html = copiedHtml([table]);
  // Figures stand right; words are kept as words, so Excel leaves "001" and "2026년 7월".
  expect(html).toContain(`<td style="mso-number-format:'\\@'">001</td>`);
  expect(html).toContain('<th style="text-align:right">매출</th>');
  expect(html).toContain('<td style="text-align:right">-</td>');
});

test.each([
  ['en', '184,203,100', '8/1', '7.03%'],
  ['ja', '184,203,100', '8月1日', '7.03%'],
])('the reader’s language writes a table in %s', async (language, amount, date, share) => {
  await i18n.changeLanguage(language);
  const table = copiedTable(
    { columns: ['d', 'n', 'p'], rows: [['2026-08-01', '184203100', '0.0703']] },
    [day, number, percent],
  );
  expect(copiedText([table]).split('\n')[1]).toBe([date, amount, share].join('\t'));
});

test('a large figure is written out, exactly, and without the noise of a double', () => {
  expect(copiedCell('184203100', number)).toBe('184,203,100');
  expect(copiedCell('-184203100.5', number)).toBe('-184,203,100.5');
  expect(copiedCell('670896.4000000004', number)).toBe('670,896.4');
  // Above the integers a JS number holds.
  expect(copiedCell('90071992547409931', number)).toBe('90,071,992,547,409,931');
  expect(copiedCell('99999', number)).toBe('99,999');
  expect(copiedCell('NaN', number)).toBe('NaN');
  expect(copiedCell(null, number)).toBe('-');
  expect(copiedCell('12.345', percent)).toBe('1,235%');
});

test('a tab or a line break in a value opens no other cell or row', () => {
  const table = copiedTable({ columns: ['name', 'n'], rows: [['a\tb\r\nc\nd', '1']] }, [
    TEXT,
    number,
  ]);
  expect(copiedText([table])).toBe('name\tn\na b c d\t1');
  const cell = new DOMParser()
    .parseFromString(copiedHtml([table]), 'text/html')
    .querySelector('td')!;
  expect(cell.querySelectorAll('br')).toHaveLength(2);
  // Excel keeps such a break inside the one cell only when it is said so.
  expect(copiedHtml([table])).toContain('<br style="mso-data-placement:same-cell">c');
});

test('a long text and a long table come whole, and nothing gives nothing', () => {
  const long = '가나다라 '.repeat(4000).trim();
  const rows = Array.from({ length: 1000 }, (_, i) => [`매장 ${i}`, String(i)]);
  const made = copied([
    el('p', [long]),
    copiedTable({ columns: ['a', 'b'], rows }, [TEXT, number]),
  ]);
  expect(made.text.startsWith(long)).toBe(true);
  expect(made.text.split('\n')).toHaveLength(1000 + 1 + 2);
  expect(made.html.match(/<tr>/g)).toHaveLength(1001);
  expect(copied([])).toEqual({ text: '', html: '' });
});

test('requested places survive copying even for figures above the compact threshold', () => {
  const score = { ...number, decimals: 3 };
  expect(copiedCell('157.18', score)).toBe('157.180');
  expect(copiedCell('100000.567', score)).toBe('100,000.567');
});
