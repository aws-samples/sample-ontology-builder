/**
 * Every physical name an install of Knoria takes that another install in the same account
 * (or region) could also want. One account may hold several installs, even in one region,
 * each told apart by its install ID (KNORIA_INSTALL_ID, asked by CloudShell's deploy.sh):
 * its stacks, worker role, dashboard, Cognito domain, Athena workgroups, AgentCore runtimes,
 * Glue database prefixes, metric namespace and Ontop's DNS namespace all carry it. What
 * CloudFormation or CDK names itself (functions, roles, buckets, log groups, tables, state
 * machines, the CloudFront policies) is named after the stack, so carries it too.
 *
 * With no install ID (the laptop release path, `mise run release:deploy`) every name is
 * the one the deployed production install has, byte for byte; it is the only install
 * without an ID. scripts/cloudshell/region.sh (install_*) names them the same way, and
 * application.settings reads the runtime ones (Glue prefixes, metric namespace) from the
 * environment the app stack sets.
 */

/** Lowercase letters and digits, a letter first, 2 to 12 (scripts/cloudshell/region.sh). */
export const INSTALL_ID = /^[a-z][a-z0-9]{1,11}$/;
/**
 * IDs refused although well formed: a stack word, or one whose names would read as the
 * legacy install's (its Athena workgroup knoria-copy) or as a prefix Knoria sweeps by.
 */
export const RESERVED_INSTALL_IDS = [
  'app',
  'data',
  'graph',
  'ontop',
  'edge',
  'copy',
  'worker',
  'codebuild',
  'deploy',
  'login',
];
/** Cognito refuses a domain prefix holding any of these. */
const COGNITO_REFUSED = /aws|amazon|cognito/;

export interface InstallNames {
  /** The install ID; undefined for the legacy (production) install. */
  id?: string;
  edgeStack: string;
  dataStack: string;
  graphStack: string;
  ontopStack: string;
  appStack: string;
  /** IAM is global and customer roles trust it by name: the account's once. */
  workerRole: string;
  /** CloudWatch dashboards are named once per account. */
  dashboard: string;
  /** Cognito domain prefixes are global within a region; the stack appends `-<account>`. */
  cognitoDomainPrefix: string;
  csvWorkgroup: string;
  copyWorkgroup: string;
  /** The search collection (OpenSearch Serverless): 3 to 32 lowercase letters, digits, -. */
  searchCollection: string;
  /** AgentCore runtime names: a letter, then letters, digits and underscores, up to 48. */
  runtimes: { steward: string; evaluator: string; answerer: string };
  /** The Glue databases the app makes at run time (application.settings). */
  csvDatabasePrefix: string;
  copyDatabasePrefix: string;
  /** The CloudWatch namespace of the app's own metrics (application.questions.emf). */
  metricNamespace: string;
  /** Ontop's private DNS namespace, in the install's VPC. */
  ontopDomain: string;
  /** Tags on every stack, and so on every resource that takes them; none for the legacy one. */
  tags: Record<string, string>;
  /**
   * What the functions read the runtime names from; none for the legacy install, whose
   * names are the code's defaults.
   */
  environment: Record<string, string>;
}

export function checkInstallId(id: string): void {
  if (!INSTALL_ID.test(id)) {
    throw new Error(
      `install ID ${id}: lowercase letters and digits, a letter first, 2 to 12 characters`,
    );
  }
  if (RESERVED_INSTALL_IDS.includes(id)) throw new Error(`install ID ${id} is reserved`);
  if (COGNITO_REFUSED.test(id)) {
    throw new Error(`install ID ${id}: Cognito refuses a domain holding aws, amazon or cognito`);
  }
}

export function installNames(id: string | undefined, region: string): InstallNames {
  if (id === undefined) {
    return {
      edgeStack: 'Knoria-Edge',
      dataStack: 'Knoria-Data',
      graphStack: 'Knoria-Graph',
      ontopStack: 'Knoria-Ontop',
      appStack: 'Knoria-App',
      workerRole: 'text2sql-api-role',
      dashboard: 'Knoria',
      cognitoDomainPrefix: 'knoria-login',
      csvWorkgroup: 'knoria',
      copyWorkgroup: 'knoria-copy',
      searchCollection: 'knoria-search',
      runtimes: {
        steward: 'knoria_steward',
        evaluator: 'knoria_evaluator',
        answerer: 'knoria_answerer',
      },
      csvDatabasePrefix: 'knoria_',
      copyDatabasePrefix: 'kcopy_',
      metricNamespace: 'Knoria',
      ontopDomain: 'knoria.internal',
      tags: {},
      environment: {},
    };
  }
  checkInstallId(id);
  // The Glue prefixes do not begin as the legacy install's (knoria_, kcopy_) do, so neither
  // install's grants nor sweeps reach the other's databases; an ID holds no underscore, so
  // one install's prefix never begins another's.
  const csvDatabasePrefix = `knoria${id}_`;
  const copyDatabasePrefix = `kcopy${id}_`;
  const metricNamespace = `Knoria/${id}`;
  return {
    id,
    edgeStack: `Knoria-${id}-Edge`,
    dataStack: `Knoria-${id}-Data`,
    graphStack: `Knoria-${id}-Graph`,
    ontopStack: `Knoria-${id}-Ontop`,
    appStack: `Knoria-${id}-App`,
    workerRole: `Knoria-${id}-Worker`,
    dashboard: `Knoria-${id}`,
    cognitoDomainPrefix: `knoria-login-${id}`,
    csvWorkgroup: `knoria-${id}`,
    copyWorkgroup: `knoria-${id}-copy`,
    searchCollection: `knoria-${id}-search`,
    runtimes: {
      steward: `knoria_${id}_steward`,
      evaluator: `knoria_${id}_evaluator`,
      answerer: `knoria_${id}_answerer`,
    },
    csvDatabasePrefix,
    copyDatabasePrefix,
    metricNamespace,
    ontopDomain: `knoria-${id}.internal`,
    tags: { 'knoria:install': id, 'knoria:region': region },
    environment: {
      KNORIA_CSV_DATABASE_PREFIX: csvDatabasePrefix,
      KNORIA_COPY_DATABASE_PREFIX: copyDatabasePrefix,
      KNORIA_METRIC_NAMESPACE: metricNamespace,
    },
  };
}
