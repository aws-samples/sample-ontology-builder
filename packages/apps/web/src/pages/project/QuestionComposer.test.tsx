import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import i18n from '../../i18n';
import { QUESTION_CHARACTERS } from '../../lib/question-limit';
import { QuestionComposer } from './QuestionComposer';

const composer = (text: string) => ({
  arriving: false,
  ready: true,
  answering: false,
  followUp: false,
  text,
  onText: vi.fn(),
  onSend: vi.fn(),
  error: null,
  models: [],
  model: undefined,
  onChooseModel: vi.fn(),
  stoppable: undefined,
  stopping: false,
  onStop: vi.fn(),
});

test('a question past the limit is kept whole, says its length and the limit, and is not sent', async () => {
  const long = '가'.repeat(QUESTION_CHARACTERS + 345);
  const props = composer(long);
  const { rerender } = render(<QuestionComposer {...props} />);
  try {
    for (const [language, expected] of [
      ['en', 'This is 10,345 characters. Shorten it to 10,000 or fewer to send it.'],
      ['ja', '10,345文字です。10,000文字以内に短くすると送信できます。'],
      ['ko', '10,345자입니다. 10,000자까지 보낼 수 있으니 줄여 주세요.'],
    ]) {
      await act(() => i18n.changeLanguage(language));
      expect(screen.getByRole('alert')).toHaveTextContent(expected);
    }
    const box = screen.getByRole('textbox');
    expect(box).toHaveValue(long);
    expect(box).not.toHaveAttribute('maxlength');
    expect(screen.getByRole('button', { name: i18n.t('project:page.send') })).toBeDisabled();
    await userEvent.type(box, '{Enter}');
    expect(props.onSend).not.toHaveBeenCalled();
    // Near the limit, a count and sent; well within it, nothing said.
    const near = '가'.repeat(QUESTION_CHARACTERS - 5);
    rerender(<QuestionComposer {...props} text={near} />);
    expect(screen.queryByRole('alert')).toBeNull();
    expect(screen.getByText('9,995 / 10,000자')).toBeInTheDocument();
    await userEvent.type(screen.getByRole('textbox'), '{Enter}');
    expect(props.onSend).toHaveBeenCalledWith(near);
    rerender(<QuestionComposer {...props} text="지난달 매출" />);
    expect(screen.queryByText(/10,000/)).toBeNull();
  } finally {
    await act(() => i18n.changeLanguage('ko'));
  }
});

test('a refused submission follows the reader language without changing the written question', async () => {
  const props = {
    arriving: false,
    ready: true,
    answering: false,
    followUp: false,
    text: '서울 고객의 매출',
    onText: vi.fn(),
    onSend: vi.fn(),
    error: new Error('지식 버전이 바뀌었습니다. 새 질문에서 다시 확인해 주세요.'),
    models: [],
    model: undefined,
    onChooseModel: vi.fn(),
    stoppable: undefined,
    stopping: false,
    onStop: vi.fn(),
  };
  const { rerender } = render(<QuestionComposer {...props} />);
  try {
    for (const [language, expected] of [
      ['en', 'The knowledge version changed. Please ask a new question to check again.'],
      ['ja', 'ナレッジのバージョンが変わりました。新しい質問で再度確認してください。'],
      ['ko', '지식 버전이 바뀌었습니다. 새 질문에서 다시 확인해 주세요.'],
    ]) {
      await act(() => i18n.changeLanguage(language));
      expect(screen.getByRole('alert')).toHaveTextContent(expected);
      expect(screen.getByRole('textbox')).toHaveValue('서울 고객의 매출');
    }
    await act(() => i18n.changeLanguage('en'));
    rerender(<QuestionComposer {...props} error={new Error('Driver diagnostic: 원본 역할')} />);
    expect(screen.getByRole('alert')).toHaveTextContent('Driver diagnostic: 원본 역할');
    expect(props.onSend).not.toHaveBeenCalled();
  } finally {
    await act(() => i18n.changeLanguage('ko'));
  }
});
