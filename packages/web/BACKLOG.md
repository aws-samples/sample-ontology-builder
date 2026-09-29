# Web backlog

What the web is known to lack, and why it waits. Items leave this file when they land.

## Parked (a product decision first)

### Project members and what the engine holds of their scope (parked 2026-09-30)

The API says, per member, which sources the engine holds their table scope on
(`GET /projects/{id}/members` and the `PUT …/members/{sub}/scope` response:
`engine: {source_id: state}`; states `held`, `firewall_only`, `scope.policy_too_large`,
`scope.location_unknown`, `scope.nothing_readable`; no entry for a member without a
scope). The web has no members screen to say it in, and no member has a scope today, so
it waits for member management to be needed (the user's call).

When it is:

- (a) A read-only members window, for the owner: each member's role, a scope summary
  (every table, or N tables and M columns left out), and under a scoped member one line
  per source: held said quietly, `firewall_only` neutral with a one-line why, the three
  refusals as a warning saying what the owner can do. Never by colour alone; ko/en/ja,
  codes mapped as `lib/jobs.ts` maps question refusals.
- (b) Editing a member's scope there (`PUT …/scope`), the engine lines from its response.
- Before either: the API gives a readable identity (email or name from Cognito), not only
  `sub` (API side).

## Next (behaviour and performance)

- A running question is read on its own while it runs, not its whole conversation every
  two seconds.
- Routes load when first visited (code splitting); the first screen does not wait for
  the knowledge map and the graph.
- The concept graph's force layout off the main thread.
- An answer's basis from the compiler's notes, not re-derived on the screen.

## Next (visual, each shown to the user before it merges)

- Layouts at 390px wide.
- The remaining pixel sizes onto the type and space tokens.
- The first screen of a project with nothing connected yet.
- Connecting a principal (needs an API).
