// @ts-check
import { defineConfig } from 'astro/config';
import { unified } from '@astrojs/markdown-remark';
import starlight from '@astrojs/starlight';
import { rehypeTableCells } from './rehype-table-cells.mjs';
import { remarkMdLinks } from './remark-md-links.mjs';

/** A sidebar label in the site's three languages. */
const label = (en, ko, ja) => ({ label: en, translations: { ko, ja } });

// https://astro.build/config
export default defineConfig({
  site: 'https://aws-samples.github.io',
  base: '/sample-ontology-builder',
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
        ko: { label: '한국어' },
        ja: { label: '日本語' },
      },
      sidebar: [
        { ...label('Overview', '개요', '概要'), link: '/' },
        { ...label('Features', '기능', '機能'), link: '/features' },
        // The three kinds of sources the ontology is built from, each with its pages.
        {
          ...label('Databases', '데이터베이스', 'データベース'),
          items: [
            { ...label('Data Sources', '데이터 소스', 'データソース'), link: '/sources' },
            {
              ...label('Database Analysis', '데이터베이스 분석', 'データベース分析'),
              link: '/analysis',
            },
          ],
        },
        {
          ...label('Documents', '문서', '文書'),
          items: [
            {
              ...label('Document Analysis', '문서 분석', '文書分析'),
              link: '/documents',
            },
          ],
        },
        {
          ...label('Concept Definitions', '개념 정의', '概念の定義'),
          items: [
            {
              ...label('Defining and Using Concepts', '개념 정의와 사용', '概念の定義と利用'),
              link: '/definitions',
            },
          ],
        },
        // What is built from them: the product calls a project's ontology its knowledge.
        {
          ...label('Ontology', '온톨로지', 'オントロジー'),
          items: [
            {
              ...label('Model and Versions', '모델과 버전', 'モデルとバージョン'),
              link: '/knowledge',
            },
            { ...label('Knowledge Graph', '지식 그래프', 'ナレッジグラフ'), link: '/graph' },
            { ...label('Search', '검색', '検索'), link: '/search' },
          ],
        },
        {
          ...label('Questions', '질문', '質問'),
          items: [
            { ...label('Question Answering', '질문과 답', '質問と回答'), link: '/answering' },
            {
              ...label('QuerySpec Compiler', 'QuerySpec 컴파일러', 'QuerySpecコンパイラー'),
              link: '/queryspec',
            },
            { ...label('Evaluation', '평가', '評価'), link: '/evaluation' },
          ],
        },
        {
          ...label('Agents and MCP', '에이전트와 MCP', 'エージェントとMCP'),
          items: [
            { ...label('Agents', '에이전트', 'エージェント'), link: '/agent' },
            { ...label('MCP', 'MCP', 'MCP'), link: '/mcp' },
            {
              ...label('Real-time Notifications', '실시간 알림', 'リアルタイム通知'),
              link: '/realtime',
            },
          ],
        },
        { ...label('Security', '보안', 'セキュリティ'), link: '/security' },
        {
          ...label('Deployment', '배포', 'デプロイ'),
          items: [
            { ...label('Guide', '가이드', 'ガイド'), link: '/deployment' },
            {
              ...label('Required Permissions', '필요 권한', '必要な権限'),
              link: '/permissions',
            },
          ],
        },
        { ...label('FAQ', 'FAQ', 'FAQ'), link: '/faq' },
      ],
    }),
  ],
});
