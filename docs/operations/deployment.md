# Install and remove Knoria

For a new AWS account, follow the [CloudShell deployment guide](../site/src/content/docs/en/deployment.md). It covers quotas, model access, settings, search options, monitoring, upgrades, cleanup and troubleshooting. The [IAM templates](iam/README.md) show the permissions the installer and CodeBuild each need. Use the [release runbook](runbook.md) for the established production deployment.

## First install

Run Bash 4 or later. The scripts require the AWS CLI and use ARM CodeBuild for container builds. Run the following commands from the reviewed checkout.

```bash
bash deploy.sh --preflight
bash deploy.sh
bash deploy.sh --info
```

Choose the region and install ID. Review the account, stacks, roles, requested options and identity before confirming. The deploy packages the current Git commit. For an explicit source, use `--source` with a commit archive, its S3 URI or a supported Git URL. Supply an initial administrator email for a new install. Configuration overrides use `KNORIA_NAME=value` entries in `--env-file`. Use `--with-ontop` when the translator is required. The model smoke uses real, billable Bedrock calls. The build installs pinned tooling, runs the smoke, builds the web app, bootstraps the application region and northern Virginia as needed, and deploys the Edge, Data, Graph, optional Ontop and App stacks in dependency order.

CloudShell can disconnect during a build. The build continues. Run `bash deploy.sh --follow` with the same region and install ID to reattach or read the build logs in CodeBuild. If source, flags or install ID are changing, review the resulting stack changes before updating.

### Region menu

The scripts share `scripts/cloudshell/region.sh`. They use an explicit `--region` first. In a terminal they offer a menu with the session region as the default. Without a terminal, set the session region or supply the flag. The menu lists these regions.

```text
ap-northeast-2 ap-northeast-1 ap-south-1 ap-southeast-1 ap-southeast-2
us-east-1 us-east-2 us-west-2 ca-central-1 sa-east-1
eu-central-1 eu-west-1 eu-west-2 eu-west-3 eu-north-1
```

Preflight checks the selected region against actual service availability, active inference profiles, Neptune engine support and account opt-in. The Edge stack's web ACL and the Nova embedding calls use northern Virginia. The remaining stacks use the chosen application region.

## Account and release boundaries

- The installer confirmation authorizes the initial stacks' IAM changes. CodeBuild invokes CDK with `--require-approval never`. A fresh account has no existing release tag or deployed App for the lineage, environment and change-set checks. The build records why source CI was not awaited and still runs the model smoke.
- The established production installation uses a single stage, the release pipeline and the `deployed-app` tag. Use a synthetic scratch project for post-deployment checks. Remove it and verify `leftovers` when finished. CloudShell installs have separate IDs. They never take over the unnamed production installation.
- An ID uses 2 to 12 lowercase letters and digits, starting with a letter. Knoria resource names and terms that Cognito prohibits in a login domain are reserved. The same ID cannot own the account-wide worker role or Edge stack in another region. An update reuses the original region and ID.
- Customer-account roles trust the worker role's identity. Removing and recreating that role with the same name requires customers to update trust. The shared bootstrap, service quotas, inference quotas and regional deployment bucket are independent of an individual installation.

## Removal

```bash
bash destroy.sh --preflight
bash destroy.sh --keep-data
# For permanent removal, select the intended installation and confirm its ID.
bash destroy.sh --install-id acme
```

`--keep-data` removes App, optional Ontop and Edge. It retains Data, Graph, Cognito, runtime Glue databases and the worker role. Full removal checks both install and region tags, disables deletion protection where required, and removes the selected installation's Neptune cluster, tables, all object versions and delete markers, Cognito users, runtime Glue databases and install-specific logs. The Neptune deletion has no final snapshot. Verify backups before approving full removal. Destroy can resume after a failure. It leaves resources with conflicting ownership tags and reports their names with a nonzero exit.

The regional deployment bucket normally survives. `--purge-deploy-bucket` removes this install's prefix and removes the bucket only when other installations have no files there. The shared CDK bootstrap resources remain. See [cleanup details](../site/src/content/docs/en/deployment.md#cleanup).
