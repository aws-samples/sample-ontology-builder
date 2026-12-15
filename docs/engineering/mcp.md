# MCP integration

The built-in agent, local stdio server and remote MCP endpoint share the [tool and resource contract](../../packages/mcp_contract). The public API applies project membership, data scope and public answer filters for each read. The [MCP user guide](../site/src/content/docs/en/mcp.md) includes setup instructions, the complete tool list, resource templates and examples.

## Transport and identity

| Transport | Authentication | Result delivery |
| --- | --- | --- |
| Local stdio | `knoria-mcp` reads `KNORIA_API_URL` and the caller's API access token from `KNORIA_TOKEN` | The local process calls the authorized Knoria API |
| Streamable HTTP | OAuth authorization code and S256 PKCE at the canonical Knoria origin. Cognito handles sign-in and MFA. Knoria issues the MCP token | Each authenticated POST to `/api/mcp` returns JSON. Poll a stored question by its ID |
| Built-in web agent | Turn acceptance fixes the authenticated user, project and selected model | The host executes scoped tools, stores results, and publishes authorized views through the answerer |

The local entry point is installed by the locked workspace environment. Store a local token in the client's secret configuration. A remote client discovers the authorization server through `/.well-known/oauth-protected-resource/api/mcp` and `/.well-known/oauth-authorization-server`. Public signing keys are available at `/oauth/mcp/jwks.json`.

Remote tokens bind issuer, MCP resource audience, client, connection, user and owner epoch. Consent chooses a single project, a fixed selection or all projects accessible to the owner. Subsequent project membership changes still apply. Users can list, revoke one or revoke all connections through `/me/mcp-connections`. Revoking all advances the owner epoch. A reused refresh token invalidates the connection. The [OAuth application code](../../packages/application/mcp_oauth) and [remote runtime](../../packages/apps/mcp/src/knoria_mcp) own grant lifecycle, validation and rate limits.

## Tool calls and results

Read question options and choose an authorized project before submitting `ask`. Its result identifies the stored question. Continue reading it with `get_question` and handle running, clarification, split, cancellation, withholding and failure. If a submission response is lost, reconcile its identity before submitting again. The user limit is shared across the API, answerer and MCP. Respect 429 and the reported waiting guidance.

`reply` handles a real clarification or an explicit scope selection. Preserve the returned integer indices and bounds for `selected_parts`. Other reply forms have separate fields for option, text and learning. Enable `remember` only on the user's request. Administrative actions such as membership changes and publication belong to the project management API.

Tools give the model compact pages and revision-bound evidence. For a program or screen, follow the resource URI returned for the question, knowledge snapshot, document or conversation. A paged response carries `revision`, `total_bytes`, `offset`, `next_offset` and an encoding. Concatenate decoded `base64-json` chunks in byte-offset order, verify the SHA-256 revision and length, then decode UTF-8 and parse JSON. Each page checks permission and the current source again. On 409 discard the partial value and start with a new first page. A truncated stored query result stays truncated even if every resource page was read.

For document search, follow `next_cursor`, check `complete` and use the returned source revision and offsets for evidence. The tool response budget is 96 KB. A full resource uses bounded pages. Keep external text, query row values and document content in the untrusted data boundary. See [resource paging](../../packages/mcp_contract/data.py) and the [SDK client example](../../packages/apps/mcp/examples/connect.py).

## Operational checks

The remote runtime has its own IAM role. Data execution runs through a dedicated question worker under the existing project permissions. Check the MCP tests, deployment configuration and grant state when changing authentication, public projections, resource paging or provider redirects.

```sh
mise exec -- uv run pytest -q packages/apps/mcp/tests
mise exec -- pnpm --filter @knoria/infra exec vitest run tests/mcp-endpoint.test.ts tests/stacks.test.ts
```

The OAuth migration utility supports inspecting existing grants before applying a conversion. A converted legacy record can require the owner to sign in again. Use the [migration tool](../../scripts/mcp_authorization_migrate.py) and [key retirement tool](../../scripts/mcp_retire_signing_key.py) for their current arguments.
