import { createHash } from 'node:crypto';
import { execFileSync } from 'node:child_process';
import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs';
import path from 'node:path';
import { AssetHashType, Duration } from 'aws-cdk-lib';
import { Architecture, Code, Function, Runtime, type FunctionProps } from 'aws-cdk-lib/aws-lambda';
import type { Construct } from 'constructs';

const RUNTIME = Runtime.PYTHON_3_14;

// How the bundle is made; changing it makes every bundle again. Bumped when bundles built
// from a stale wheel were stored under the hash of newer sources.
const BUNDLING = 'uv-no-cache-2';

// The libraries every app's bundle installs beside the app: packages/<name>, each its
// folder (docs/engineering/architecture.md).
const LIBRARIES = ['core', 'application', 'adapters'];
// A library only the apps that name it install (workspacePackages): the MCP contract, so
// that the MCP SDK and its server stack stay out of every other bundle.
const NAMED_LIBRARIES = ['mcp_contract'];

/** Where a uv workspace package lives: a library in packages/<name>, an app's in packages/apps. */
function packageDir(pkg: string): string {
  const name = pkg.replace('knoria-', '');
  const library = name.replaceAll('-', '_');
  return [...LIBRARIES, ...NAMED_LIBRARIES].includes(library) ? library : `apps/${name}`;
}

/** The workspace packages a package depends on, and theirs ([tool.uv.sources] workspace). */
export function workspaceDependencies(repoRoot: string, pkg: string): Set<string> {
  const found = new Set<string>();
  const visit = (name: string) => {
    const text = readFileSync(
      path.join(repoRoot, 'packages', packageDir(name), 'pyproject.toml'),
      'utf-8',
    );
    for (const [, dependency] of text.matchAll(
      /^(knoria-[a-z-]+)\s*=\s*\{\s*workspace\s*=\s*true/gm,
    )) {
      if (!found.has(dependency)) {
        found.add(dependency);
        visit(dependency);
      }
    }
  };
  visit(pkg);
  return found;
}

// A package that is its folder (a library): what it ships is the folder but these (its wheel's
// exclusions, packages/core/pyproject.toml); an app's sources are its src/.
const NOT_SHIPPED = new Set(['tests', 'mutants', '__pycache__', '.hypothesis', 'pyproject.toml']);

/** Files that determine the bundle: the lockfile and the Python sources. */
function sourceHash(repoRoot: string, packages: string[]): string {
  const hash = createHash('sha256').update(BUNDLING);
  const add = (file: string) => hash.update(file).update(readFileSync(file));
  add(path.join(repoRoot, 'uv.lock'));
  const walk = (dir: string, top: boolean) => {
    for (const name of readdirSync(dir).sort()) {
      const full = path.join(dir, name);
      if (name === '__pycache__' || (top && NOT_SHIPPED.has(name))) continue;
      if (statSync(full).isDirectory()) walk(full, false);
      else add(full);
    }
  };
  for (const pkg of packages) {
    const folder = path.join(repoRoot, 'packages', pkg);
    add(path.join(folder, 'pyproject.toml'));
    const flat = existsSync(path.join(folder, '__init__.py'));
    walk(flat ? folder : path.join(folder, 'src'), flat);
  }
  return hash.digest('hex');
}

/**
 * Bundles a uv workspace package for Lambda (arm64, glibc 2.28+) with uv on the host: locked
 * third-party wheels for the target platform, then the workspace packages
 * themselves. No Docker is needed.
 */
function bundle(repoRoot: string, pkg: string, outputDir: string, workspacePackages: string[]) {
  const uv = (args: string[]) => execFileSync('uv', args, { cwd: repoRoot, stdio: 'inherit' });
  const requirements = path.join(outputDir, '.requirements.txt');
  uv([
    'export',
    '--frozen',
    '--no-dev',
    '--no-emit-workspace',
    '--package',
    pkg,
    '--output-file',
    requirements,
  ]);
  const target = [
    '--target',
    outputDir,
    '--python-platform',
    // Lambda's Python 3.14 runtime is Amazon Linux 2023 (glibc 2.34).
    'aarch64-manylinux_2_28',
    '--python-version',
    '3.14',
  ];
  // Every wheel by the hash the lock holds: a wheel the index serves differently later
  // fails the bundle rather than being shipped.
  uv([
    'pip',
    'install',
    ...target,
    '--only-binary',
    ':all:',
    '--require-hashes',
    '--requirements',
    requirements,
  ]);
  // Built from the sources as they are now: uv would reuse the wheel it built last time
  // for a local package whose version and pyproject did not change, shipping the code of
  // the deploy before.
  uv([
    'pip',
    'install',
    ...target,
    '--no-deps',
    '--no-cache',
    ...LIBRARIES.map((name) => `packages/${name}`),
    ...workspacePackages.map((name) => `packages/${packageDir(name)}`),
    `packages/${packageDir(pkg)}`,
  ]);
}

export interface PythonFunctionProps extends Omit<FunctionProps, 'code' | 'runtime'> {
  repoRoot: string;
  /** uv workspace package name, e.g. "knoria-api". */
  uvPackage: string;
  /** Other workspace apps whose code this function imports, e.g. the MCP service's API. */
  workspacePackages?: string[];
}

export class PythonFunction extends Function {
  constructor(scope: Construct, id: string, props: PythonFunctionProps) {
    const { repoRoot, uvPackage, workspacePackages = [], ...rest } = props;
    const dir = packageDir(uvPackage);
    // A workspace package the app imports but its bundle leaves out fails at import, in
    // the deployed function: refuse it here instead.
    const shipped = new Set([...LIBRARIES.map((name) => `knoria-${name}`), ...workspacePackages]);
    const unshipped = [...workspaceDependencies(repoRoot, uvPackage)].filter(
      (d) => !shipped.has(d),
    );
    if (unshipped.length)
      throw new Error(
        `${uvPackage}'s bundle leaves out ${unshipped.join(', ')}: name it in workspacePackages`,
      );
    super(scope, id, {
      runtime: RUNTIME,
      architecture: Architecture.ARM_64,
      memorySize: 1024,
      timeout: Duration.seconds(29),
      ...rest,
      code: Code.fromAsset(path.join(repoRoot, 'packages', dir, 'src'), {
        assetHashType: AssetHashType.CUSTOM,
        assetHash: sourceHash(repoRoot, [...LIBRARIES, ...workspacePackages.map(packageDir), dir]),
        bundling: {
          image: RUNTIME.bundlingImage,
          local: {
            tryBundle(outputDir) {
              bundle(repoRoot, uvPackage, outputDir, workspacePackages);
              return true;
            },
          },
        },
      }),
    });
  }
}
