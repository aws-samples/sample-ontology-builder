import js from '@eslint/js';
import reactHooks from 'eslint-plugin-react-hooks';
import globals from 'globals';
import tseslint from 'typescript-eslint';

export default tseslint.config(
  {
    ignores: [
      'dist',
      '.e2e-dist',
      'src/lib/api/schema.gen.ts',
      'test-results',
      'playwright-report',
    ],
  },
  {
    extends: [js.configs.recommended, ...tseslint.configs.recommended],
    files: ['**/*.{ts,tsx}'],
    languageOptions: { globals: globals.browser },
    plugins: { 'react-hooks': reactHooks },
    rules: reactHooks.configs.recommended.rules,
  },
  {
    // Every word on the screen comes from src/i18n/locales: no Korean anywhere else.
    files: ['src/**/*.{ts,tsx}'],
    ignores: ['src/i18n/**', 'src/**/*.test.{ts,tsx}', 'src/test-setup.ts'],
    rules: {
      'no-restricted-syntax': [
        'error',
        {
          selector: 'Literal[value=/[가-힣]/]',
          message: '화면 문구는 src/i18n/locales에 두고 t()로 씁니다.',
        },
        {
          selector: 'TemplateElement[value.raw=/[가-힣]/]',
          message: '화면 문구는 src/i18n/locales에 두고 t()로 씁니다.',
        },
        {
          selector: 'JSXText[value=/[가-힣]/]',
          message: '화면 문구는 src/i18n/locales에 두고 t()로 씁니다.',
        },
      ],
    },
  },
  {
    // A test waits as long as its finds do (test-wait.ts): vi.waitFor's default is a second.
    files: ['src/**/*.test.{ts,tsx}'],
    rules: {
      'no-restricted-syntax': [
        'error',
        {
          selector: "CallExpression[callee.object.name='vi'][callee.property.name='waitFor']",
          message: 'Wait with waitUntil from src/test-wait.ts.',
        },
      ],
    },
  },
  {
    // A model's markdown may carry what a prompt told it to leak: it is drawn in one place
    // (markdown-render, loaded on its own through ModelMarkdown).
    files: ['src/**/*.{ts,tsx}'],
    ignores: [
      'src/components/markdown-render.tsx',
      'src/components/markdown-render.test.tsx',
      'src/components/ModelMarkdown.tsx',
    ],
    rules: {
      'no-restricted-imports': [
        'error',
        {
          paths: [
            {
              name: 'react-markdown',
              message: 'Render model markdown with components/ModelMarkdown.',
            },
          ],
          patterns: [
            {
              group: ['**/markdown-render'],
              message: 'Render model markdown with components/ModelMarkdown.',
            },
          ],
        },
      ],
    },
  },
);
