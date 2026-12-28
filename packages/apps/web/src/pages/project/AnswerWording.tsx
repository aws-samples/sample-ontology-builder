import { keys } from '../../lib/query-keys';
import { createContext } from 'react';
import { useQuery, type QueryClient } from '@tanstack/react-query';
import { request } from '../../lib/api';
import { locale, type Language } from '../../i18n';
import type { Question } from '../../lib/questions';

export const AnswerWordingProject = createContext<string | null>(null);

type Wording = {
  language: Language;
  original: Record<string, string>;
  translated: Record<string, string>;
};

export function answerTexts(question: Question): Record<string, string> {
  if (!question.answer || question.withheld) return {};
  const fields: Record<string, string> = {
    message: question.answer.message,
    reason_shown: question.answer.reason_shown ?? '',
  };
  question.answer.evidence?.forEach((e, index) => {
    fields[`evidence.${index}.text`] = e.text;
    fields[`evidence.${index}.about`] = e.about;
  });
  return Object.fromEntries(Object.entries(fields).filter(([, text]) => text?.trim()));
}

export function needsWording(question: Question, language: Language) {
  if (!['answered', 'chat'].includes(question.status) || question.withheld) return false;
  const text = Object.values(answerTexts(question)).join(' ');
  if (!/\p{L}/u.test(text)) return false;
  if (question.response_language && question.response_language !== language) return true;
  if (language === 'en') return /[\uac00-\ud7a3\u3040-\u30ff\u3400-\u9fff]/.test(text);
  if (language === 'ja')
    return (
      /[\uac00-\ud7a3]/.test(text) ||
      (!/[\u3040-\u30ff\u3400-\u9fff]/.test(text) && /[a-z]/i.test(text))
    );
  return !/[\uac00-\ud7a3]/.test(text) && /\p{L}/u.test(text);
}

export function applyWording(question: Question, fields: Record<string, string>): Question {
  if (!question.answer || question.withheld) return question;
  return {
    ...question,
    answer: {
      ...question.answer,
      message: fields.message ?? question.answer.message,
      reason_shown: fields.reason_shown ?? question.answer.reason_shown,
      evidence: question.answer.evidence?.map((e, index) => ({
        ...e,
        text: fields[`evidence.${index}.text`] ?? e.text,
        about: fields[`evidence.${index}.about`] ?? e.about,
      })),
    },
  };
}

/** A question in the words its card shows it in: translated, once that has come. */
export function wordedQuestion(
  client: QueryClient,
  projectId: string,
  question: Question,
): Question {
  const language = locale();
  if (!needsWording(question, language)) return question;
  const read = client.getQueryData<Wording>(
    keys.answerWording(projectId, question.id, language, answerTexts(question)),
  );
  return read ? applyWording(question, read.translated) : question;
}

export function useAnswerWording(projectId: string, question: Question) {
  const language = locale();
  const original = answerTexts(question);
  const needed = needsWording(question, language);
  const read = useQuery({
    queryKey: keys.answerWording(projectId, question.id, language, original),
    queryFn: async () => {
      const result = await request<Wording>(
        `/projects/${encodeURIComponent(projectId)}/chat/questions/${encodeURIComponent(question.id)}/wording`,
        {
          method: 'POST',
          body: JSON.stringify({ language }),
        },
      );
      if (
        result.language !== language ||
        Object.keys(result.original).length !== Object.keys(original).length ||
        Object.entries(original).some(
          ([key, text]) => result.original[key] !== text || !result.translated[key]?.trim(),
        )
      ) {
        throw new Error('Answer wording changed while being translated');
      }
      return result;
    },
    enabled: needed,
    retry: false,
    staleTime: Infinity,
  });
  const pending = needed && read.isPending;
  // Keep numbers and source quotes visible while their explanations are translated.
  const fields =
    read.data?.translated ??
    (pending ? Object.fromEntries(Object.keys(original).map((key) => [key, ''])) : {});
  return {
    question: needed ? applyWording(question, fields) : question,
    pending,
    failed: needed && read.isError,
    retry: () => void read.refetch(),
  };
}
