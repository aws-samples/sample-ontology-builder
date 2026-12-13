import type { Messages } from '../../messages';
import type ko from '../ko/projects';

export default {
  loading: 'Loading projects',
  heading: 'Connect your knowledge, and discover answers.',
  lede: 'Weave data, documents and APIs into one context, and carry questions through to answers with evidence.',
  new: 'New project',
  settings: 'Project settings',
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
    namePlaceholder: 'e.g. Revenue and customers',
    nameHint: 'A name the people you work with will recognise.',
    description: 'Description',
    descriptionPlaceholder: 'e.g. Ask about revenue, paying customers and stock flows by product.',
    descriptionHint:
      'Say what you want to learn, so colleagues see what this project is for. You can change it later.',
    languages: 'Knowledge languages',
    languagesHint:
      'The languages the analysis writes names, descriptions and synonyms in. The meaning is analyzed once; the other languages are translations of the same knowledge. Each person picks their own screen language.',
    languageRequired: 'Select at least one language.',
    languageAll: 'All (Korean, English, Japanese)',
    languageKo: 'Korean',
    languageEn: 'English',
    languageJa: 'Japanese',
    baseLocked:
      'Analyses keep writing in the base language first set ({{language}}). The languages chosen are made from that knowledge and shown in each reader’s language.',
    nextTitle: 'Once it is made',
    next: {
      connect: {
        title: 'Connect data',
        caption:
          'Connect Glue, S3 Tables, a relational database or CSV; its tables are analyzed into knowledge',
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
    edit: 'Edit {{name}}',
    editShort: 'Edit',
    delete: 'Delete {{name}}',
    deleteShort: 'Delete',
    open: 'Open project {{name}}',
    openShort: 'Open',
    noDescription: 'No description yet.',
    updatedWhen: 'Updated {{when}}',
    role: { owner: 'Owner', editor: 'Editor', viewer: 'Viewer' },
  },
  edit: {
    title: 'Edit project',
    submit: 'Save',
    saving: 'Saving',
    transcribe: 'Transcribe audio and video',
    transcribeHint:
      'Speech in audio and video documents is transcribed by AWS Transcribe, and the transcript is analyzed like any other document. When off, audio and video documents are not analyzed.',
    transcribeOwner: 'Only the project owner can change this.',
  },
  remove: {
    title: 'Delete project',
    warning: "Deletes the project '{{name}}'. This cannot be undone.",
    what: {
      knowledge: 'Every knowledge version, the knowledge graph and the proposals awaiting review',
      sources:
        'Connections and analyses, uploaded CSV and imported tables, documents and their analyses',
      questions: 'Questions and answers, and conversations with Knoria AI',
    },
    kept: 'Data in the connected databases (Glue, S3 Tables, relational databases) was only read and stays as it is.',
    type: "Type the project name '{{name}}' to delete it",
    submit: 'Delete for good',
    deleting: 'Deleting',
  },
} satisfies Messages<typeof ko>;
