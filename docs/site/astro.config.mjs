// @ts-check
import { readdirSync } from 'node:fs';
import { defineConfig } from 'astro/config';
import { unified } from '@astrojs/markdown-remark';
import starlight from '@astrojs/starlight';
import { rehypeTableCells } from './rehype-table-cells.mjs';
import { remarkMdLinks } from './remark-md-links.mjs';

const base = '/sample-ontology-builder';

// Old language bookmarks point to the same topic in the English guide.
const guides = readdirSync(new URL('./src/content/docs/en/', import.meta.url))
  .filter((file) => /\.mdx?$/.test(file))
  .map((file) => file.replace(/\.mdx?$/, ''))
  .map((name) => name === 'index' ? '' : `/${name}`);
const legacyRoutes = Object.fromEntries(
  ['ko', 'ja'].flatMap((locale) =>
    guides.map((topic) => [`/${locale}${topic}`, `${base}/en${topic}/`]),
  ),
);

// https://astro.build/config
export default defineConfig({
  site: 'https://aws-samples.github.io',
  base,
  redirects: legacyRoutes,
  // One pipeline for Markdown and MDX pages alike: the link rewrite and the table cell widths.
  markdown: {
    processor: unified({ remarkPlugins: [remarkMdLinks], rehypePlugins: [rehypeTableCells] }),
  },
  integrations: [
    starlight({
      title: 'Knoria',
      disable404Route: true,
      components: { Hero: './src/components/DocsHero.astro' },
      logo: { src: './src/content/docs/assets/logo.svg', alt: 'Knoria' },
      favicon: '/favicon.svg',
      customCss: ['./src/styles/site.css'],
      defaultLocale: 'en',
      locales: {
        en: { label: 'English' },


      },
      sidebar: [
        { label: 'Overview', link: '/' },
        { label: 'Features', link: '/features' },
        // The three kinds of sources the ontology is built from, each with its pages.
        {
          label: 'Databases',
          items: [
            { label: 'Data Sources', link: '/sources' },
            {
              label: 'Database Analysis',
              link: '/analysis',
            },
          ],
        },
        {
          label: 'Documents',
          items: [
            {
              label: 'Document Analysis',
              link: '/documents',
            },
          ],
        },
        {
          label: 'Concept Definitions',
          items: [
            {
              label: 'Defining and Using Concepts',
              link: '/definitions',
            },
          ],
        },
        // What is built from them: the product calls a project's ontology its knowledge.
        {
          label: 'Ontology',
          items: [
            {
              label: 'Model and Versions',
              link: '/knowledge',
            },
            { label: 'Knowledge Graph', link: '/graph' },
            { label: 'Search', link: '/search' },
          ],
        },
        {
          label: 'Questions',
          items: [
            { label: 'Question Answering', link: '/answering' },
            {
              label: 'QuerySpec Compiler',
              link: '/queryspec',
            },
            { label: 'Evaluation', link: '/evaluation' },
          ],
        },
        {
          label: 'Agents and MCP',
          items: [
            { label: 'Agents', link: '/agent' },
            { label: 'MCP', link: '/mcp' },
            {
              label: 'Real-time Notifications',
              link: '/realtime',
            },
          ],
        },
        { label: 'Security', link: '/security' },
        {
          label: 'Deployment',
          items: [
            { label: 'Guide', link: '/deployment' },
            {
              label: 'Required Permissions',
              link: '/permissions',
            },
          ],
        },
        { label: 'FAQ', link: '/faq' },
      ],
    }),
  ],
});
