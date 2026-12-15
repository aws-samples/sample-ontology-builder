# Knoria documentation

| If you want to… | Start here |
| --- | --- |
| Connect a source, ask a question or use the web app | [Product guide](site/src/content/docs/en/index.mdx) · [Published documentation](https://aws-samples.github.io/sample-ontology-builder/en/) |
| Install Knoria in an AWS account | [Deployment guide](operations/deployment.md) · [IAM policies](operations/iam/README.md) |
| Run a release, investigate a failure or roll back | [Operations runbook](operations/runbook.md) · [Security](operations/security.md) · [Security change record](operations/security-changes.md) |
| Contribute to the implementation | [Architecture and package boundaries](engineering/architecture.md) · [Architecture diagram](engineering/diagrams/architecture.png) |

## Engineering references

| Area | Guides |
| --- | --- |
| Knowledge and ingestion | [Building and reviewing knowledge](engineering/knowledge.md) · [Source and document processing](engineering/sources-and-documents.md) · [Web sources](engineering/web-sources.md) |
| Asking questions | [Knowledge selection](engineering/knowledge-access.md) · [Query compiler](engineering/query-compiler.md) · [Answer contracts](engineering/answer-contracts.md) |
| Agents and delivery | [Agent chat](engineering/agents.md) · [MCP](engineering/mcp.md) · [Streaming and notifications](engineering/realtime.md) |
| Verification and maintenance | [Answer evaluation](engineering/evaluation.md) · [Identifier migrations](engineering/identifier-migrations.md) |

## Preview the product guide

Run these commands from the repository root.

```sh
pnpm --dir docs/site install --frozen-lockfile
pnpm --dir docs/site dev
```

Run `pnpm --dir docs/site build` to generate the published site in `docs/site/dist/`.

Keep experiment results, draft plans and local deployment records in the Git-ignored `docs/local/` or `docs/working-doc/` directories.
