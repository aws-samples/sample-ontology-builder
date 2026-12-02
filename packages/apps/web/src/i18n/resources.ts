import koCommon from './locales/ko/common';
import koConcepts from './locales/ko/concepts';
import koDocuments from './locales/ko/documents';
import koKnowledge from './locales/ko/knowledge';
import koNotes from './locales/ko/notes';
import koProject from './locales/ko/project';
import koProjects from './locales/ko/projects';
import koReview from './locales/ko/review';
import koEvaluation from './locales/ko/evaluation';
import koSources from './locales/ko/sources';
import koAgent from './locales/ko/agent';
import koSourceContext from './locales/ko/sourceContext';
import koServer from './locales/ko/server';
import koRefusals from './locales/ko/refusals';
import koPrompts from './locales/ko/prompts';
import koConnections from './locales/ko/connections';

export const ko = {
  refusals: koRefusals,
  server: koServer,
  sourceContext: koSourceContext,
  agent: koAgent,
  common: koCommon,
  projects: koProjects,
  project: koProject,
  sources: koSources,
  knowledge: koKnowledge,
  concepts: koConcepts,
  documents: koDocuments,
  notes: koNotes,
  review: koReview,
  evaluation: koEvaluation,
  prompts: koPrompts,
  connections: koConnections,
};

/** Korean, always here (it is also what every other language's keys are typed by); the
 * others are fetched when chosen (index.ts), not sent to every visitor. */
export const resources = { ko };

const loading = new Map<string, Promise<Record<string, unknown>>>();

/** A language's namespaces, fetched once: one module each, in its own chunk. */
export function load(language: 'en' | 'ja') {
  let found = loading.get(language);
  if (!found) {
    found = fetchLanguage(language);
    loading.set(language, found);
  }
  return found;
}

async function fetchLanguage(language: 'en' | 'ja') {
  const namespaces = Object.keys(ko) as (keyof typeof ko)[];
  const modules = await Promise.all(
    namespaces.map((ns) =>
      language === 'en' ? import(`./locales/en/${ns}.ts`) : import(`./locales/ja/${ns}.ts`),
    ),
  );
  return Object.fromEntries(namespaces.map((ns, n) => [ns, modules[n].default]));
}
