import enCommon from './locales/en/common';
import enConcepts from './locales/en/concepts';
import enDocuments from './locales/en/documents';
import enKnowledge from './locales/en/knowledge';
import enNotes from './locales/en/notes';
import enProject from './locales/en/project';
import enProjects from './locales/en/projects';
import enSources from './locales/en/sources';
import jaCommon from './locales/ja/common';
import jaConcepts from './locales/ja/concepts';
import jaDocuments from './locales/ja/documents';
import jaKnowledge from './locales/ja/knowledge';
import jaNotes from './locales/ja/notes';
import jaProject from './locales/ja/project';
import jaProjects from './locales/ja/projects';
import jaSources from './locales/ja/sources';
import koCommon from './locales/ko/common';
import koConcepts from './locales/ko/concepts';
import koDocuments from './locales/ko/documents';
import koKnowledge from './locales/ko/knowledge';
import koNotes from './locales/ko/notes';
import koProject from './locales/ko/project';
import koProjects from './locales/ko/projects';
import koSources from './locales/ko/sources';

export const ko = {
  common: koCommon,
  projects: koProjects,
  project: koProject,
  sources: koSources,
  knowledge: koKnowledge,
  concepts: koConcepts,
  documents: koDocuments,
  notes: koNotes,
};

export const resources = {
  ko,
  en: {
    common: enCommon,
    projects: enProjects,
    project: enProject,
    sources: enSources,
    knowledge: enKnowledge,
    concepts: enConcepts,
    documents: enDocuments,
    notes: enNotes,
  },
  ja: {
    common: jaCommon,
    projects: jaProjects,
    project: jaProject,
    sources: jaSources,
    knowledge: jaKnowledge,
    concepts: jaConcepts,
    documents: jaDocuments,
    notes: jaNotes,
  },
};
