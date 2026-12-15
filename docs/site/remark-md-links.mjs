import { basename } from 'node:path';

/**
 * Pages link to each other the way a repository browser reads them (`./analysis.md`,
 * `./index.mdx`). The site serves every page as a folder (`/en/analysis/`), so the same
 * link is rewritten for the site: the extension goes, an index becomes its folder, and a
 * page that is not an index climbs one folder first.
 */
function walk(node, visit) {
  if (node.type === 'link' || node.type === 'definition') visit(node);
  for (const child of node.children ?? []) walk(child, visit);
}

export function remarkMdLinks() {
  return (tree, file) => {
    const index = /^index\.mdx?$/.test(basename(file?.path ?? ''));
    walk(tree, (node) => {
      const url = node.url;
      // Another site, a mail address, an anchor on this page, a path from the site's root.
      if (!url || /^[a-z][a-z0-9+.-]*:/i.test(url) || url.startsWith('#') || url.startsWith('/'))
        return;
      const found = url.match(/^(.*?)\.mdx?(#.*)?$/);
      if (!found) return;
      let path = found[1];
      if (!index) path = path.startsWith('./') ? `../${path.slice(2)}` : `../${path}`;
      path = path.replace(/(^|\/)index$/, '$1');
      const slash = path === '' || path.endsWith('/') ? '' : '/';
      node.url = `${path}${slash}${found[2] ?? ''}`;
    });
  };
}
