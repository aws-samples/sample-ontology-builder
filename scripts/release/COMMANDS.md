# Release tooling migration (T1)

Both versions ran only against PATH fakes and synthetic inputs. No service was called.

The old scripts were copied to temporary directories; filesystem paths and evaluation configuration (ids, gold paths, versions and report stems) were substituted. The old scripts ran with zsh and the new scripts with Bash. Tool invocations below omit read-only git queries and wrapper processes. Parallel evaluation calls are sorted because sibling scheduling is nondeterministic.

## merge-one.sh
```text
git fetch -q origin main
ci_status last
uv run python scripts/precommit.py --range HEAD..<candidate>
git merge-tree --write-tree HEAD <candidate>
git commit-tree tree -p HEAD -p <candidate> -m trial
git merge --no-ff --no-commit <candidate>
git commit -q -m 'Merge branch '"'"'t1-dry-run-feature'"'"''
pnpm install --frozen-lockfile
uv sync --frozen -q
uv run mypy
mise run lint
uv run python scripts/rollback_check.py
git push -q origin main
```
```diff
(no command differences)
```

## deploy-release.sh
```text
git fetch -q origin main
ci_status green <record>
lockf -k <deploy-lock>
git fetch -q <repo> <candidate>
git checkout -q --detach <candidate>
uv sync -q --frozen
pnpm install --frozen-lockfile
pnpm --filter @knoria/web build
pnpm exec cdk diff Knoria-App --exclusively
mise run deploy-app
```
```diff
--- old/deploy-release.sh
+++ new/deploy-release.sh
@@ -1,8 +1,8 @@
 git fetch -q origin main
 ci_status green <record>
+lockf -k <deploy-lock>
 git fetch -q <repo> <candidate>
 git checkout -q --detach <candidate>
-lockf -k <deploy-lock>
 uv sync -q --frozen
 pnpm install --frozen-lockfile
 pnpm --filter @knoria/web build
```

## n3-parallel.sh
```text
uv run python scripts/release/ops_deployed.py evaluate synthetic-parallel fixture-parallel.jsonl --version 7 --out docs/local/eval/t1-dry-run/parallel-1.json
uv run python scripts/release/ops_deployed.py evaluate synthetic-parallel fixture-parallel.jsonl --version 7 --out docs/local/eval/t1-dry-run/parallel-2.json
uv run python scripts/release/ops_deployed.py evaluate synthetic-parallel fixture-parallel.jsonl --version 7 --out docs/local/eval/t1-dry-run/parallel-3.json
uv run python scripts/release/ops_deployed.py evaluate synthetic-primary fixture-primary.jsonl --version 12 --out docs/local/eval/t1-dry-run/primary-1.json
uv run python scripts/release/ops_deployed.py evaluate synthetic-primary fixture-primary.jsonl --version 12 --out docs/local/eval/t1-dry-run/primary-2.json
uv run python scripts/release/ops_deployed.py evaluate synthetic-primary fixture-primary.jsonl --version 12 --out docs/local/eval/t1-dry-run/primary-3.json
uv run python scripts/release/ops_deployed.py evaluate synthetic-primary fixture-second.jsonl --version 12 --out docs/local/eval/t1-dry-run/customer-1.json
uv run python scripts/release/ops_deployed.py evaluate synthetic-primary fixture-second.jsonl --version 12 --out docs/local/eval/t1-dry-run/customer-2.json
uv run python scripts/release/ops_deployed.py evaluate synthetic-primary fixture-second.jsonl --version 12 --out docs/local/eval/t1-dry-run/customer-3.json
```
```diff
(no command differences)
```


## Gates and failure handling

The merge keeps both freeze locations, the red/unread CI refusal, the historical CI-fix
exception, range hooks, the accepted queue, commit hooks, locked dependency installation,
mypy, lint, rollback-check, the HEAD check and fast-forward push. It uses the existing
`merge_queue.sh` instead of a second queue implementation. Only the matching accepted
commit is removed from the queue, after a successful push.

The deploy keeps green CI, the on-main/direct-parent CI-of-record rule, a clean deploy
tree, the CDK context, the split flag, IAM and Cognito checks, and the existing deploy-app
checks. The lock now includes checkout. A one-parent descendant cannot stand in for a
merge of the candidate, and failure to obtain the CDK diff stops before deploy-app.
Values are passed to the locked shell as arguments, not interpolated shell code.

The postcheck keeps the warm-up, three suites of three runs, one retry and throttle counts.
Project ids, gold paths, the parallel version and legacy report stems are local configuration.
Every child status is collected; a stale report or a failed command with a report is no
longer counted as a successful attempt. Logs for merge/deploy use separate temporary
folders, allowing branch names with slashes without treating them as paths.

`ops-with-env.py` was read but is not a dependency of these scripts; it remains a local
workaround. No extra runtime wrapper was introduced.

## Verification

`scripts/tests/test_release_scripts.py` supplies fake git, CI, mise, uv, pnpm and
lockf executables. Unknown fake invocations fail. It exercises refusal paths and successful
command ordering, paths with spaces, report retries and failed background work. Tests for
the existing queue and deploy helpers run beside it. No real release command is needed.
The calling mise tasks can also be inspected without execution:

```sh
mise run --dry-run release:merge candidate reviewed-branch
mise run --dry-run release:deploy candidate
mise run --dry-run release:postcheck sample 12
```

ShellCheck runs in lint when installed; an absent ShellCheck is silently skipped.
See `docs/operations/runbook.md` for configuration and invocation.
