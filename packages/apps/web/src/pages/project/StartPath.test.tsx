import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import type { AnalysisRun } from '../../lib/analyses';
import { StartPath } from './StartPath';

test('a project with no data is at its first step, which can be done from there', async () => {
  const start = vi.fn();
  render(<StartPath sources={0} running={undefined} canEdit onStart={start} />);
  expect(screen.getByRole('heading', { name: '먼저 데이터를 이어 주세요' })).toBeInTheDocument();
  const steps = screen.getAllByRole('listitem');
  expect(steps.map((s) => s.getAttribute('data-state'))).toEqual(['now', 'next', 'next']);
  expect(steps[0]).toHaveAttribute('aria-current', 'step');
  // One way in leads; the line above says what comes after, not how asking goes.
  expect(screen.getByRole('button', { name: '데이터베이스 연결' })).toHaveClass('button-primary');
  expect(screen.getByRole('button', { name: '문서 올리기' })).not.toHaveClass('button-primary');
  expect(screen.getByText(/아래 세 단계를 거치면/)).toBeInTheDocument();
  expect(screen.queryByText(/되물어 배우고, 배운 것은/)).toBeNull();
  await userEvent.click(screen.getByRole('button', { name: 'CSV 올리기' }));
  expect(start).toHaveBeenCalledWith('csv');
  await userEvent.click(screen.getByRole('button', { name: '데이터베이스 연결' }));
  expect(start).toHaveBeenLastCalledWith('database');
});

test('a viewer is told who starts it, and a project analyzing says how far it has come', () => {
  const { rerender } = render(
    <StartPath sources={0} running={undefined} canEdit={false} onStart={() => {}} />,
  );
  expect(screen.queryByRole('button')).toBeNull();
  // Not asked for what they cannot do.
  expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent(
    '아직 이어진 데이터가 없습니다',
  );
  expect(screen.getByText('프로젝트 편집자가 데이터를 이으면 시작됩니다.')).toBeInTheDocument();
  const run = { stage: 'profile', profiled_done: 3, table_count: 8 } as AnalysisRun;
  rerender(<StartPath sources={1} running={run} canEdit onStart={() => {}} />);
  expect(screen.getByRole('heading', { name: '지식이 자라는 중입니다' })).toBeInTheDocument();
  expect(screen.getAllByRole('listitem').map((s) => s.getAttribute('data-state'))).toEqual([
    'done',
    'now',
    'next',
  ]);
  expect(screen.getByRole('status')).toHaveTextContent('분석 중 · ');
  expect(screen.getByRole('status')).toHaveTextContent('3/8');
  expect(screen.getByText(/화면을 닫아도 분석은 계속됩니다/)).toBeInTheDocument();
});
