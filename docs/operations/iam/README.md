# CloudShell IAM templates

Use these templates for an initial [CloudShell deployment](../deployment.md). Review and grant the effective permissions before allowing a user or role to start the build.

| Principal | Policy | Responsibility |
| --- | --- | --- |
| Person running CloudShell | [Installer policy](deploy-user-policy.json) | Upload the source archive, create the CodeBuild stack and role, start and monitor builds, create the first login and run preflight |
| CodeBuild service role | [Build policy](codebuild-policy.json) | Bootstrap when absent, create the named installation worker role, verify model access, deploy stacks and clean up retained resources when destroying an install |
| CDK bootstrap deployment and execution roles | Created by CDK | The build assumes the deploy role. CloudFormation creates resources under its execution role. |

Replace `<ACCOUNT_ID>` in the installer policy. The build policy uses account wildcards with Knoria or CDK role-name restrictions. Both CloudFormation build templates contain exactly the statements in the build policy. Update all three together and run `scripts/tests/test_cloudshell_deploy.py`. The CloudShell installer can create and direct the more powerful build role. Grant the installer policy only to principals trusted with that authority.

The default bootstrap execution role uses `AdministratorAccess`. For a narrower installation, an account administrator can create an execution policy and pre-bootstrap both regions. The build preserves an existing bootstrap stack.

```bash
aws iam create-policy --policy-name knoria-cfn-exec \
  --policy-document file://docs/operations/iam/codebuild-policy.json
for region in "$APP_REGION" us-east-1; do
  npx cdk bootstrap "aws://$ACCOUNT_ID/$region" \
    --cloudformation-execution-policies "arn:aws:iam::$ACCOUNT_ID:policy/knoria-cfn-exec"
done
```

The templates cover CloudFormation and bootstrap, named IAM roles, Lambda and queues, data storage and catalogs, Step Functions, network resources, Neptune, optional Ontop, Bedrock and AgentCore, edge and authentication resources, monitoring and release assets. The [English permissions guide](../../site/src/content/docs/en/permissions.md) describes the service checks, customer grants and runtime roles.
