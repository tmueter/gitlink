# Issue tracker: Forgejo

Issues and specs for this repo live in the Forgejo repo `dreamer/gitlink` on http://192.168.178.20:3000. Read and write them through the MCP server `gitlink-192-168-178-20-3000` (tools `mcp__gitlink-192-168-178-20-3000__*`, logged in as `claude-bot`). Do not use `gh`: the `github` remote is only a backup and has no issues.

## Conventions

- **Create an issue**: `create_issue` (owner `dreamer`, repo `gitlink`). Always assign it to milestone „gitlink“ (ID 9).
- **Read an issue**: `get_issue_by_index`, plus `list_issue_comments` for its comments.
- **List issues**: `list_repo_issues` with state and label filters.
- **Comment on an issue**: `create_issue_comment`.
- **Apply / remove labels**: `add_issue_labels` / `remove_issue_labels` (label ids from `list_repo_labels`).
- **Close**: `issue_state_change` to `closed`.
- **Blocking**: always via the script, never via the MCP server:
  `python3 /home/dreamer/Claude/Dev/gitlink/skill/gitlink/gitlink.py abhaengigkeit --repo dreamer/gitlink --issue <blocked> --blockiert-durch <blocker>`
  (add `--entfernen` to remove; without `--blockiert-durch` it lists `result.blocked_by`). These are native Forgejo dependencies, visible in the web UI.

Write issues in German.

## When a skill says "publish to the issue tracker"

Create a Forgejo issue as above.

## When a skill says "fetch the relevant ticket"

Read it as in **Read an issue** above.

## Wayfinding operations

Used by `/wayfinder`. The **map** is a single issue with **child** issues as tickets.

- **Map**: a single issue labelled `wayfinder:map`, holding the Destination / Notes / Decisions-so-far / Not-yet-specified / Out-of-scope body.
- **Child ticket**: Forgejo has no sub-issues. Put `Teil von #<map>` as the first line of the child body, and keep a task list of the children (`- [ ] #<n> <title>`) in a `## Tickets` section of the map body. Labels: `wayfinder:<type>` (`research`/`prototype`/`grilling`/`task`). Milestone „gitlink“ (ID 9).
- **Blocking**: native Forgejo dependencies via `gitlink.py abhaengigkeit` (see above). A ticket is unblocked when every blocker is closed.
- **Frontier query**: list the open issues of the map's task list, drop any with an open blocker (`gitlink.py abhaengigkeit --issue <n>` → `blocked_by`) or an assignee; first in map order wins.
- **Claim**: assign the ticket to `dreamer` (`update_issue` with assignees), the session's first write.
- **Resolve**: `create_issue_comment` with the answer, then close it, tick it in the map's task list, and append a context pointer (gist + link) to the map's Decisions-so-far.
