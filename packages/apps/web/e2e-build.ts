import type { Plugin } from 'vite';

const owners = {
  projectPage: (id: string) => id.endsWith('/src/pages/project/ProjectPage.tsx'),
  projectArea: (id: string) => id.includes('/src/pages/project/'),
  sqlFormatter: (id: string) => id.includes('/node_modules/sql-formatter/'),
  highlighter: (id: string) => id.includes('/node_modules/highlight.js/'),
  markdown: (id: string) => id.includes('/node_modules/react-markdown/'),
};

export type E2eBundleOwnership = {
  version: 1;
  chunks: Record<keyof typeof owners, string[]>;
};

type Chunk = {
  fileName: string;
  modules: Record<string, { renderedLength: unknown }>;
};

/** Emitted code ownership, including libraries folded into an entry or shared chunk. */
export function bundleOwnership(chunks: Chunk[]): E2eBundleOwnership {
  const result: E2eBundleOwnership = {
    version: 1,
    chunks: { projectPage: [], projectArea: [], sqlFormatter: [], highlighter: [], markdown: [] },
  };
  for (const chunk of chunks) {
    const modules: string[] = [];
    for (const [id, info] of Object.entries(chunk.modules)) {
      const length = info.renderedLength;
      if (typeof length !== 'number' || !Number.isFinite(length) || length < 0) {
        throw new Error(`E2E bundle ownership has invalid renderedLength in ${chunk.fileName}`);
      }
      if (length > 0) modules.push(id.replaceAll('\\', '/').split('?')[0]);
    }
    for (const name of Object.keys(owners) as (keyof typeof owners)[]) {
      if (modules.some(owners[name])) result.chunks[name].push(chunk.fileName);
    }
  }
  for (const [name, files] of Object.entries(result.chunks)) {
    if (!files.length) throw new Error(`E2E bundle ownership is missing: ${name}`);
    files.sort();
  }
  return result;
}

/** Enabled only by e2e:build; no module paths are written into the served artifact. */
export function e2eBundleOwnership(): Plugin {
  return {
    name: 'e2e-bundle-ownership',
    apply: 'build',
    generateBundle(_options, bundle) {
      const chunks = Object.values(bundle).filter((output) => output.type === 'chunk');
      this.emitFile({
        type: 'asset',
        fileName: 'e2e-bundle-ownership.json',
        source: JSON.stringify(bundleOwnership(chunks)),
      });
    },
  };
}
