/**
 * The names one AWS account holds once, whatever the region: the edge stack (always in
 * us-east-1, where CloudFront takes its web ACL from) and the worker role (IAM is global).
 * An install named after its region (CloudShell's deploy.sh sets KNORIA_REGIONAL_NAMES=1)
 * ends them in its region, so the account can hold an install in each region; the laptop
 * release path keeps the names its deployment has. scripts/cloudshell/build-deploy.sh,
 * build-destroy.sh and region.sh name them the same way.
 */
export interface InstallNames {
  edgeStack: string;
  workerRole: string;
  /** Ends the app stack's account-wide names (AppStackProps.accountWideNameSuffix). */
  accountWideNameSuffix?: string;
}

export function installNames(region: string, regional: boolean): InstallNames {
  if (!regional) return { edgeStack: 'Knoria-Edge', workerRole: 'text2sql-api-role' };
  if (!/^[a-z]{2}(-[a-z]+)+-\d+$/.test(region)) throw new Error(`not a region name: ${region}`);
  return {
    edgeStack: `Knoria-Edge-${region}`,
    workerRole: `text2sql-api-role-${region}`,
    accountWideNameSuffix: region,
  };
}
