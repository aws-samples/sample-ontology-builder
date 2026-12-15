# Security change record

Before deploying an IAM, trust, network or resource-policy change, review the synthesized difference against the deployed installation. Record the affected stack and roles, added or removed actions and resources, principals and conditions, reviewer decision, verification and rollback. Never include credentials, customer records or secret values.

Append a release entry with a date and commit reference. Start its first bullet with the literal `- Security diff: ` followed by the reviewed difference. Supporting details can follow on subsequent lines. The normal CDK approval mode is `broadening`. A noninteractive release requesting `KNORIA_APPROVAL=never` needs an entry added since `deployed-app`. Moving this document, copying a heading, or retaining an entry already in the deployed version cannot authorize a change.

## Historical approvals

The original signed-off wording through commit `e06b6e1270e20ad33d3ec12bd86aef9137d14f86` remains part of the audit record. Its Git blob is `eb0fae529f97b0e0c0e84f2de0219ace4be5d082`. An auditor with a source archive or shallow checkout can [read the immutable original ledger](https://github.com/aws-samples/sample-ontology-builder/blob/e06b6e1270e20ad33d3ec12bd86aef9137d14f86/docs/SECURITY-CHANGES.md). Use Git to read the original from a checkout containing that commit.

```sh
git show e06b6e1270e20ad33d3ec12bd86aef9137d14f86:docs/SECURITY-CHANGES.md
```

| Period | Reviewed areas in the original ledger |
| --- | --- |
| September and October 2026 | Bootstrap and cross-region exports, scoped reader roles, origin verification, IAM reductions, retention, split questions, evaluation, copy and CSV catalogs, AgentCore, MCP, file and document workflows, streaming and WebSockets |
| November 2026 | Project review, MCP authorization and revocation, search backends, pinned prompts, knowledge review, supply-chain controls, isolated document conversion and transcription |
| December 2026 | JDBC provisioning, access logs, encrypted alarms, container monitoring, CSV reimport, the Ontop task role, alarm and queue policies, CloudFront password-field encryption, Corretto image and rollout checks |

## Entries after the migration
