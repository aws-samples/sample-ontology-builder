import { act, render, screen } from '@testing-library/react';
import { expect, test, vi } from 'vitest';
import i18n from '../../i18n';
import { QuestionComposer } from './QuestionComposer';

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
