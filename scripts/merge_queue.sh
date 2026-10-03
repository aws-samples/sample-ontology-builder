#!/bin/bash
# Whether merging CANDIDATE onto HEAD makes an accepted, not yet merged unit conflict that
# merges clean onto HEAD now (a merge reordered past a unit waiting its turn).
#   scripts/merge_queue.sh CANDIDATE   exit 0: none; exit 6: names each one
# The queue is one "<commit> <name>" a line, '#' a comment, in $KNORIA_MERGE_QUEUE, else
# the common git dir's knoria/merge-queue (beside the identifier list, never committed).
# The merged tree is a dangling commit: no ref moves.
set -euo pipefail
candidate=$(git rev-parse "$1^{commit}")
queue=${KNORIA_MERGE_QUEUE:-$(git rev-parse --git-common-dir)/knoria/merge-queue}
[ -s "$queue" ] || exit 0
tree=$(git merge-tree --write-tree HEAD "$candidate" | head -1) || exit 0  # conflicts: the merge says so
trial=$(git commit-tree "$tree" -p HEAD -p "$candidate" -m trial)
broke=()
while read -r unit name; do
  case "$unit" in "" | \#*) continue ;; esac
  sha=$(git rev-parse -q --verify "$unit^{commit}") || { broke+=("${name:-$unit}(unknown)"); continue; }
  [ "$sha" = "$candidate" ] && continue
  git merge-tree --write-tree HEAD "$sha" >/dev/null 2>&1 || continue  # its author re-merges main already
  git merge-tree --write-tree "$trial" "$sha" >/dev/null 2>&1 || broke+=("${name:-$unit}($unit)")
done <"$queue"
[ ${#broke[@]} -eq 0 ] || { echo "merge-queue: merging $1 makes accepted units conflict: ${broke[*]}"; exit 6; }
