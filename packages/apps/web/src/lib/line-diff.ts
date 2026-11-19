export type DiffLine = { op: 'same' | 'add' | 'del'; text: string };

// Past this many line pairs between the first and last change, the middle is shown as
// removed then added instead of matched line by line (a table of this many cells).
const MOST_CELLS = 2_000_000;

/**
 * The lines of `after` against `before`: the longest common subsequence of lines, with
 * the unchanged lines at both ends taken off first, so a small edit to a long text costs
 * little.
 */
export function lineDiff(before: string, after: string): DiffLine[] {
  const a = before.split('\n');
  const b = after.split('\n');
  let start = 0;
  while (start < a.length && start < b.length && a[start] === b[start]) start++;
  let endA = a.length;
  let endB = b.length;
  while (endA > start && endB > start && a[endA - 1] === b[endB - 1]) {
    endA--;
    endB--;
  }
  const same = (lines: string[]) => lines.map((text): DiffLine => ({ op: 'same', text }));
  const head = same(a.slice(0, start));
  const tail = same(a.slice(endA));
  const midA = a.slice(start, endA);
  const midB = b.slice(start, endB);
  return [...head, ...middle(midA, midB), ...tail];
}

function middle(a: string[], b: string[]): DiffLine[] {
  const del = (text: string): DiffLine => ({ op: 'del', text });
  const add = (text: string): DiffLine => ({ op: 'add', text });
  if (a.length * b.length > MOST_CELLS) return [...a.map(del), ...b.map(add)];
  const n = a.length;
  const m = b.length;
  // lengths[i * (m + 1) + j]: the common subsequence of a[i..] and b[j..].
  const lengths = new Uint32Array((n + 1) * (m + 1));
  for (let i = n - 1; i >= 0; i--) {
    for (let j = m - 1; j >= 0; j--) {
      lengths[i * (m + 1) + j] =
        a[i] === b[j]
          ? lengths[(i + 1) * (m + 1) + j + 1] + 1
          : Math.max(lengths[(i + 1) * (m + 1) + j], lengths[i * (m + 1) + j + 1]);
    }
  }
  const out: DiffLine[] = [];
  let i = 0;
  let j = 0;
  while (i < n && j < m) {
    if (a[i] === b[j]) {
      out.push({ op: 'same', text: a[i] });
      i++;
      j++;
    } else if (lengths[(i + 1) * (m + 1) + j] >= lengths[i * (m + 1) + j + 1]) {
      out.push(del(a[i++]));
    } else {
      out.push(add(b[j++]));
    }
  }
  return [...out, ...a.slice(i).map(del), ...b.slice(j).map(add)];
}

export type DiffHunk = DiffLine | { op: 'skip'; count: number };

/** The changed lines with `context` unchanged lines around each; longer runs are skipped. */
export function diffHunks(lines: DiffLine[], context = 3): DiffHunk[] {
  const near = lines.map(() => false);
  lines.forEach((line, at) => {
    if (line.op === 'same') return;
    for (let k = Math.max(0, at - context); k <= Math.min(lines.length - 1, at + context); k++) {
      near[k] = true;
    }
  });
  const out: DiffHunk[] = [];
  lines.forEach((line, at) => {
    if (near[at]) return void out.push(line);
    const last = out.at(-1);
    if (last?.op === 'skip') last.count++;
    else out.push({ op: 'skip', count: 1 });
  });
  return out;
}
