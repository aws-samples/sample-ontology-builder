import i18n from '../../i18n';
import type { AgentTurn } from '../../lib/agentChat';
import { timeText, turnTime } from './progress-trace';

const said = (language: string) => {
  const t = i18n.getFixedT(language, 'agent');
  return [4.8, 24, 59, 60, 132, 4503].map((seconds) => timeText(t, seconds));
};

test('time is said in seconds, and from a minute up in minutes and seconds', async () => {
  for (const language of ['en', 'ja', 'ko']) await i18n.changeLanguage(language);
  expect(said('ko')).toEqual(['4.8초', '24초', '59초', '1분 0초', '2분 12초', '75분 3초']);
  expect(said('en')).toEqual(['4.8s', '24s', '59s', '1m 0s', '2m 12s', '75m 3s']);
  expect(said('ja')).toEqual(['4.8秒', '24秒', '59秒', '1分0秒', '2分12秒', '75分3秒']);
});

test('a finished turn says a tenth only of a short time', () => {
  const t = i18n.getFixedT('ko', 'agent');
  const took = (ms: number) =>
    turnTime(
      t,
      {
        status: 'completed',
        created_at: '2026-10-24T03:12:00.000Z',
        finished_at: new Date(Date.parse('2026-10-24T03:12:00.000Z') + ms).toISOString(),
      } as AgentTurn,
      Date.parse('2026-10-24T09:00:00.000Z'),
    );
  expect([840, 6000, 6420, 24_000, 59_700, 131_600].map(took)).toEqual([
    '0.8초',
    '6초',
    '6.4초',
    '24초',
    '1분 0초',
    '2분 12초',
  ]);
});
