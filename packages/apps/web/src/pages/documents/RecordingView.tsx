import { useQuery } from '@tanstack/react-query';
import { Play } from 'lucide-react';
import { forwardRef, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { clock, documentsApi, type Segment } from '../../lib/documents';
import { keys } from '../../lib/query-keys';
import type { Mark } from '../../lib/documents';
import { marked } from './SourceText';

/** The recording itself, played beside its transcript: the original file, as it was
 * uploaded (its link fetched as the original's is to open it). */
export const RecordingPlayer = forwardRef<
  HTMLMediaElement,
  { projectId: string; documentId: string; mediaType: string }
>(function RecordingPlayer({ projectId, documentId, mediaType }, ref) {
  const { t } = useTranslation('documents');
  const file = useQuery({
    queryKey: [...keys.documentPart(projectId, documentId, 'file', 0)],
    queryFn: () => documentsApi.file(projectId, documentId),
    // The link is signed for a while: fetched again before it lapses.
    staleTime: 5 * 60_000,
  });
  if (!file.data) return <div className="recording-player loading" aria-hidden="true" />;
  const label = t('viewer.recording');
  return mediaType.startsWith('video/') ? (
    <video
      ref={ref as React.Ref<HTMLVideoElement>}
      className="recording-player"
      src={file.data.url}
      controls
      preload="metadata"
      aria-label={label}
    />
  ) : (
    <audio
      ref={ref as React.Ref<HTMLAudioElement>}
      className="recording-player"
      src={file.data.url}
      controls
      preload="metadata"
      aria-label={label}
    />
  );
});

/** Where each line of a recording's segment is in its text (the transcript's lines, in
 * order), so a quote's line is the one its start falls in. */
export function linesOf(segment: Segment) {
  let cursor = 0;
  return segment.blocks.map((block) => {
    const at = Math.max(0, segment.text.indexOf(block.text, cursor));
    cursor = at + block.text.length;
    return { ...block, at };
  });
}

/** The moment a place in the segment's text is said: its line's start. */
export function momentOf(segment: Segment, offset: number): number | null {
  const lines = linesOf(segment);
  const line = [...lines].reverse().find((l) => l.at <= offset) ?? lines[0];
  return line?.start_s ?? segment.start_s;
}

/** A recording's transcript, a line a turn: its time plays it from there, its words are
 * marked as any document's are. */
export function RecordingLines({
  segment,
  marks,
  onPick,
  onPlay,
}: {
  segment: Segment;
  marks: Mark[];
  onPick: (id: string) => void;
  onPlay: (seconds: number) => void;
}) {
  const { t } = useTranslation('documents');
  const lines = linesOf(segment);
  if (!lines.length) return <p className="segment-text">{segment.text}</p>;
  return (
    <ol className="recording-lines">
      {lines.map((line) => {
        const time = line.start_s ?? null;
        // "[01:23 S2] words": the time is its button, the speaker a tag, the words marked.
        const head = /^\[[\d:]+(?: (S\d+))?\] /.exec(line.text);
        const skip = head?.[0].length ?? 0;
        const words: ReactNode[] = marked(
          { start: line.at + skip, text: line.text.slice(skip) },
          marks,
          onPick,
        );
        return (
          <li key={line.at}>
            {time !== null && (
              <button
                type="button"
                className="recording-time"
                aria-label={t('viewer.playFrom', { time: clock(time) })}
                onClick={() => onPlay(time)}
              >
                <Play size={11} aria-hidden="true" />
                {clock(time)}
              </button>
            )}
            {head?.[1] && <span className="recording-speaker">{head[1]}</span>}
            <span className="recording-words">{words}</span>
          </li>
        );
      })}
    </ol>
  );
}
