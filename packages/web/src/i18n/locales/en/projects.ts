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
    name: 'Name',
    description: 'Description',
    cancel: 'Cancel',
    submit: 'Create',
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
