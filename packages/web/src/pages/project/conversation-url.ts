import { useSearchParams } from 'react-router';

/**
 * The conversation open is part of the address: a link, a reload or a sign-in begun
 * again opens it; switching conversations moves through history like pages.
 */
export function useConversationInUrl(): [string | null, (id: string | null) => void] {
  const [params, setParams] = useSearchParams();
  const current = params.get('conversation');
  const setCurrent = (id: string | null) =>
    setParams((previous) => {
      const next = new URLSearchParams(previous);
      if (id) next.set('conversation', id);
      else next.delete('conversation');
      return next;
    });
  return [current, setCurrent];
}
