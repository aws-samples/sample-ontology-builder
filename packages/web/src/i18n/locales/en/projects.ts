import type { Messages } from '../../messages';
import type ko from '../ko/projects';

export default {
  loading: 'Loading projects',
  heading: 'Connect your knowledge, and discover answers.',
  lede: 'Weave data, documents and APIs into one context, and carry questions through to answers with evidence.',
  new: 'New project',
  search: 'Search projects',
  searchPlaceholder: 'Search by name or description',
  clearSearch: 'Clear search',
  sort: 'Sort projects',
  sortRecent: 'Recently updated',
  sortName: 'By name',
  errorTitle: 'Something needs attention',
  retry: 'Try again',
  noMatch: 'No projects match',
  noMatchHint: 'Try another search.',
  create: {
    intro:
      'A project is one area of work. Connect its databases and documents, and their concepts and relations are woven into one body of knowledge; ask questions on it and get answers with their evidence.',
    name: 'Name',
    namePlaceholder: 'e.g. Game revenue and players',
    nameHint: 'A name the people you work with will recognise.',
    description: 'Description',
    descriptionPlaceholder:
      'e.g. Ask about revenue, paying players and currency flows across our games.',
    descriptionHint:
      'Say what you want to learn, so colleagues see what this project is for. You can change it later.',
    nextTitle: 'Once it is made',
    next: {
      connect: {
        title: 'Connect data',
        caption: 'Connect Glue, S3 Tables, JDBC or CSV; its tables are analysed into knowledge',
      },
      documents: {
        title: 'Upload documents',
        caption: 'Concepts and definitions are drawn from policies and plans and tied to the data',
      },
      ask: {
        title: 'Ask',
        caption:
          'Ask in words: answered through the knowledge in SQL; unknown words are asked back and learned',
      },
    },
    cancel: 'Cancel',
    submit: 'Create',
    creating: 'Creating',
  },
  welcome: {
    greetingName: 'Welcome, {{name}}',
    greeting: 'Welcome',
    title: 'Shall we create your first project?',
    lede: 'Connect databases, CSV files, documents and APIs to a project, and the concepts and relations inside them are woven into one knowledge. Ask questions on that knowledge and get answers with evidence.',
    create: 'Create your first project',
  },
  card: {
    open: 'Open project {{name}}',
    openShort: 'Open',
    noDescription: 'No description yet.',
    updated: 'Updated',
  },
} satisfies Messages<typeof ko>;
