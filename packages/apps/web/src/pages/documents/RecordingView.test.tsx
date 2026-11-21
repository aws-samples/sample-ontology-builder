import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, vi } from 'vitest';
import type { Segment } from '../../lib/documents';
import type { Mark } from '../../lib/documents';
import { DocumentViewer } from './DocumentViewer';
import { momentOf } from './RecordingView';

const text =
  '[00:00 S1] 이번 회의를 시작합니다.\n[01:05 S2] NPU는 첫 결제일이 기준일인 유저입니다.';
const segment: Segment = {
  index: 0,
  kind: 'audio',
  page: null,
  start_s: 0,
  end_s: 72,
  title: '00:00-01:12',
  text,
  blocks: [
    { text: '[00:00 S1] 이번 회의를 시작합니다.', box: null, start_s: 0, end_s: 4 },
    {
      text: '[01:05 S2] NPU는 첫 결제일이 기준일인 유저입니다.',
      box: null,
      start_s: 65,
      end_s: 72,
    },
  ],
  image_key: null,
};
const quote = 'NPU는 첫 결제일이 기준일인 유저';
const mark = (active: boolean): Mark => ({
  evidence: {
    segment: 0,
    quote,
    start: text.indexOf(quote),
    end: text.indexOf(quote) + quote.length,
    box: null,
  },
  id: 'statement:s1',
  active,
});

let played: number[];
beforeEach(() => {
  // jsdom has no media playback: where it is and that it was asked to play are kept.
  played = [];
  const at = new WeakMap<HTMLMediaElement, number>();
  Object.defineProperty(HTMLMediaElement.prototype, 'currentTime', {
    configurable: true,
    get() {
      return at.get(this) ?? 0;
    },
    set(value: number) {
      at.set(this, value);
    },
  });
  HTMLMediaElement.prototype.play = function () {
    played.push(this.currentTime);
    return Promise.resolve();
  };
  vi.stubGlobal(
    'fetch',
    vi.fn(async () =>
      Response.json({ url: 'https://example.com/meeting.m4a', media_type: 'audio/mp4' }),
    ),
  );
});
afterEach(() => vi.unstubAllGlobals());

function viewer(marks: Mark[], picked: string[] = []) {
  return (
    <QueryClientProvider client={new QueryClient()}>
      <DocumentViewer
        projectId="p1"
        documentId="d1"
        mediaType="audio/mp4"
        outline={[
          {
            index: 0,
            kind: 'audio',
            page: null,
            start_s: 0,
            end_s: 72,
            title: '',
            has_image: false,
            summary: '',
            evidence: 1,
          },
        ]}
        at={0}
        segment={segment}
        onGo={() => {}}
        marks={marks}
        onPick={(id) => picked.push(id)}
      />
    </QueryClientProvider>
  );
}

test('a recording plays beside its transcript, each turn from its own time', async () => {
  const picked: string[] = [];
  render(viewer([mark(false)], picked));
  const player = await screen.findByLabelText('녹음·녹화 원본');
  expect(player.tagName).toBe('AUDIO');
  expect(player).toHaveAttribute('src', 'https://example.com/meeting.m4a');
  // The turn's time is its button, its speaker a tag; the words are the transcript's.
  expect(screen.getByText('S2')).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: '01:05부터 재생' }));
  expect(played).toEqual([65]);
  // A claim's words are marked in its line, and picked from there.
  await userEvent.click(screen.getByText(quote));
  expect(picked).toEqual(['statement:s1']);
});

test('a claim chosen in a recording cues the player to its line, without playing', async () => {
  const { rerender } = render(viewer([mark(false)]));
  const player = (await screen.findByLabelText('녹음·녹화 원본')) as HTMLMediaElement;
  expect(player.currentTime).toBe(0);
  rerender(viewer([mark(true)]));
  expect(player.currentTime).toBe(65);
  expect(played).toEqual([]);
  expect(momentOf(segment, 0)).toBe(0);
  expect(momentOf(segment, text.length - 1)).toBe(65);
});
