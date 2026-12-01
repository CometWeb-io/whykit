# Command reference

Every `whykit` command, what it does and the options it takes. Run
`whykit <command> --help` for the full help text of one command; this page is
checked against the same argument parser by the test suite, so a flag listed
here exists and every flag that exists is listed.

From a source checkout, prefix commands with `uv run` (see
[How-to guides](guide.md#run-whykit-from-a-checkout)).

## Global behaviour

- `whykit --version` (or `-V`) prints the version; `whykit --help` lists the
  commands grouped by job: **author** (`init`, `adopt`, `new`, `review`,
  `evidence`, `scope`), **check** (`lint`, `check`, `affected`, `status`, `trace`, `history`,
  `diff`, `snapshot`, `verify-snapshot`), **explore** (`query`, `retrieve`, `context`,
  `pack`, `graph`, `backlinks`, `impact`), **integrate** (`connect`, `install-hooks`,
  `explorer-index`, `serve`, `completion`) and **maintain** (`policy`, `rules`,
  `doctor`, `recover`). The table below follows the same order.
- `--root DIR` selects the vault. Every command that reads a vault accepts it
  after the command name, before the command name (`whykit --root DIR lint`),
  and, for `new`, `review` and `evidence`, before or after the action. `adopt`
  also spells it `--into`, and `serve` also takes the vault as an argument.
  Without it, WhyKit walks up from the current directory to the nearest
  `Home.md` plus `00-context/`.
- `--today YYYY-MM-DD` evaluates review dates as of a fixed day, so a result
  does not change overnight. Use it in CI when you need reproducibility.
- `--json` writes one JSON document to stdout; the contract, schemas and error
  objects are in [Automation](automation.md). Commands with several output
  formats take `--format` too, and there `--json` is the same as
  `--format json`. `snapshot` and `explorer-index` always write JSON and accept
  `--json` only for symmetry; `snapshot --format` picks the snapshot version,
  not an output format.
- An unknown option prints a `hint:` naming the help of the exact command you
  ran, e.g. `whykit review list -h`.
- Errors go to stderr with a `hint:` line naming the fix. Set `WHYKIT_DEBUG=1`
  to get a Python traceback for a bug report instead.
- Read commands keep a parse cache in the vault's `.whykit/cache/`, so a second
  run on a large vault skips notes that did not change. Output is identical
  with or without it. `--no-cache`, placed before the command
  (`whykit --no-cache lint`), or `WHYKIT_NO_CACHE=1` turns it off; deleting
  the directory is always safe. See [Performance](performance.md#parse-cache).

## Commands

| Command | Does | Options | More |
|---|---|---|---|
| `init <dir>` | Create a vault from the bundled template | `--force`, `--profile` (gtm), `--full`, `--minimal`, `--json` | [How-to](guide.md#create-a-vault) |
| `adopt <source>` | Inventory existing Markdown; stage it with `--write`, or compare a normalized tree read-only with `--compare DIR` | `--into` (or `--root`), `--profile`, `--owner`, `--write`, `--compare`, `--json` | [How-to](guide.md#already-have-a-pile-of-markdown) |
| `new decision <title>` | Create a decision record and its decision-log row; with `--from FILE`, promote an existing ADR into one (a dry run that prints the mapping until `--write`) | `--from`, `--write`, `--owner`, `--status`, `--source`, `--supersedes`, `--review-by`, `--applies-to`, `--watch-term`, `--sensitivity`, `--json`, `--root` | [How-to](guide.md#promote-an-adopted-adr) |
| `new evidence` | Append a source to the evidence register | `--source`, `--type`, `--location`, `--claims`, `--date`, `--accessed`, `--sensitivity`, `--json`, `--root` | [Classification](data-classification.md#evidence-rows) |
| `new note <title>` | Create a draft note in a workstream | `--workstream`, `--type`, `--owner`, `--sensitivity`, `--link-from`, `--json`, `--root` | [How-to](guide.md#create-records) |
| `review list` | Show upcoming and overdue reviews | `--due-days`, `--overdue-only`, `--owner`, `--today`, `--json`, `--root` | [How-to](guide.md#record-a-review) |
| `review approve <target>` | Preview approval; apply the unchanged snapshot with its reviewed hash | `--reviewer`, `--next-review`, `--today`, `--write`, `--expect-hash`, `--json`, `--root` | [How-to](guide.md#approve-a-decision) |
| `review record <target>` | Append a review event; `confirmed` moves `review_by` forward | `--reviewer`, `--outcome`, `--next-review`, `--note`, `--today`, `--json`, `--root` | [Concepts](concepts.md#the-review-cycle) |
| `evidence list` | List active and retired evidence | `--state`, `--json`, `--root` | [How-to](guide.md#retire-evidence) |
| `evidence retire <E-NNN>` | Retire a source without deleting its ID | `--why`, `--replaced-by`, `--today`, `--json`, `--root` | [How-to](guide.md#retire-evidence) |
| `scope suggest [D-NNN…]` | Suggest `applies_to` patterns from Git history and quote paths named in the decision. `--write` uses Git-backed patterns to fill in unscoped decisions. | `--repo`, `--all`, `--min-commits`, `--max-files`, `--write`, `--json`, `--root` | [Affected decisions](affected.md#let-git-suggest-the-scope) |
| `scope check` | Check live decisions' `applies_to` patterns against tracked files and their `watch_terms` against source files: dead patterns, broad patterns, unseen terms, unscoped decisions | `--repo`, `--strict`, `--json`, `--root` | [Affected decisions](affected.md#keep-scopes-honest) |
| `lint [paths…]` | Check the vault, or some files in it; `--format` picks `text`, `json`, `sarif` (SARIF 2.1.0 for code scanning) or `github` (workflow annotations) | `--strict`, `--quiet`, `--json`, `--format`, `--no-orphans`, `--no-secrets`, `--today`, `--root` | [Rules](rules.md), [CI](ci.md) |
| `check` | Run a named policy gate (`local`, `ci`, `release` or your own; default `ci`); `--format` picks `text`, `json` or `github` | `--profile`, `--base`, `--head`, `--today`, `--json`, `--format`, `--root` | [CI](ci.md) |
| `affected` | List the live decisions whose `applies_to` scope covers changed or planned files, with their review signals (retired, missing or stale sources, changed captured sources, overdue or failed reviews), the files no decision covers and the decisions without a scope; `--adr DIR` reads plain ADR files without a vault; never judges the change itself | `--repo`, `--adr`, `--files`, `--diff-file`, `--base`, `--compare-to`, `--max-sensitivity`, `--format`, `--strict`, `--today`, `--json`, `--root` | [Affected decisions](affected.md) |
| `status` | Summarize vault health and the review queue | `--due-days`, `--strict`, `--today`, `--json`, `--root` | [Concepts](concepts.md#the-review-cycle) |
| `trace` | Trace each decision to its evidence; flag missing, retired or stale sources | `--decision`, `--gaps-only`, `--max-age-days`, `--strict`, `--today`, `--json`, `--root` | [How-to](guide.md#trace-decisions-to-their-evidence) |
| `history` | Verify that accepted reasoning and earlier review events were not rewritten between two commits, or (`--staged`) in the staged changes, for pre-commit | `--base`, `--head`, `--staged`, `--json`, `--root` | [Concepts](concepts.md#lifecycle) |
| `diff` | Show what a change does to the decisions: new, superseded and archived decisions with their supersession chain, status and review-date moves, evidence added, retired or re-sourced, decisions citing changed evidence, and lint findings introduced or fixed. Reads both commits from Git without a checkout; `--format` picks `text`, `json`, `markdown` (a pull request comment) or `github` (workflow annotations) | `--base`, `--head`, `--today`, `--json`, `--format`, `--root` | [CI](ci.md#decision-diff-comment) |
| `snapshot` | Write a deterministic fingerprint of governed content; `--format v2` (default) normalizes line endings and a byte-order mark, `v1` hashes raw bytes | `--output`, `--compact`, `--format`, `--today`, `--json`, `--root` | [How-to](guide.md#snapshot-and-detect-drift) |
| `verify-snapshot <snapshot>` | Compare the vault with a snapshot | `--today`, `--json`, `--root` | [How-to](guide.md#snapshot-and-detect-drift) |
| `query [text]` | Search and filter records; optionally use BM25 text ranking | `--type`, `--status`, `--owner`, `--sensitivity`, `--source`, `--tag`, `--canonical-only`, `--limit`, `--ranking`, `--json`, `--root` | [Retrieval](retrieval.md) |
| `retrieve <text>` | Rank current scoped documents using BM25 and typed dependency proximity; always JSON | `--root`, `--valid-on`, `--validity`, `--decision-role`, `--type`, `--status`, `--owner`, `--sensitivity`, `--max-sensitivity`, `--source`, `--tag`, `--canonical-only`, `--limit`, `--json` | [Retrieval](retrieval.md#hybrid-retrieval) |
| `agent eval` | Score supplied JSONL responses offline; always JSON, without model calls | `--cases`, `--responses`, `--min-pass-rate`, `--json` | [Evaluation](agent-evaluation.md) |
| `agent preflight` | Inspect explicit decision dependencies; optionally require current compiled context; always JSON, never execution authority | `--root`, `--proposal`, `--context`, `--max-sensitivity`, `--today`, `--json` | [Preflight](agent-preflight.md) |
| `workspace status <manifest>` | Report private local counts across explicitly listed vaults; always JSON | `--today`, `--json` | [Workspace](workspace.md) |
| `compile-context [targets…]` | Compile scoped decision premises, references and history within a total UTF-8 JSON byte budget | `--root`, `--query`, `--ranking`, `--max-docs`, `--max-bytes`, `--max-sensitivity`, `--today`, `--for`, `--json` | [Compiled context](compiled-context.md) |
| `verify-context <report>` | Recompute a compiled context and refuse stale or altered inputs | `--root`, `--max-sensitivity`, `--today`, `--json` | [Compiled context](compiled-context.md) |
| `deep-impact <target>` | Explain possible typed dependency paths with bounded traversal | `--root`, `--max-depth`, `--max-nodes`, `--max-sensitivity`, `--json` | [Dependency graph](dependency-graph.md) |
| `knowledge-at` | Separate a pinned Git revision from explicit validity intervals | `--root`, `--recorded-revision`, `--valid-on`, `--target`, `--max-nodes`, `--max-sensitivity`, `--json` | [Temporal graph](temporal-graph.md) |
| `import github` | Preview or capture a saved REST issue, PR or workflow-run object without fetching or granting authority | `--root`, `--input`, `--evidence`, `--kind`, `--repository`, `--recorded-at`, `--write`, `--expect-hash`, `--json` | [GitHub imports](github-import.md) |
| `artifact capture` | Preview a local evidence capture; apply only its reviewed input hash | `--root`, `--evidence`, `--source-file`, `--recorded-at`, `--write`, `--expect-hash`, `--json` | [Claims and captures](claims.md) |
| `claim create <statement>` | Preview a source-linked draft claim and persist the reviewed content | `--root`, `--title`, `--owner`, `--links`, `--sensitivity`, `--valid-from`, `--valid-until`, `--today`, `--write`, `--expect-hash`, `--json` | [Claims and captures](claims.md) |
| `claim list` | List claims within an explicit local sensitivity ceiling | `--root`, `--max-sensitivity`, `--json` | [Claims and captures](claims.md) |
| `claim show <C-NNN>` | Inspect one claim within an explicit local sensitivity ceiling | `--root`, `--max-sensitivity`, `--json` | [Claims and captures](claims.md) |
| `claim verify <C-NNN>` | Check captured anchors and declared source freshness; no truth or identity assertion | `--root`, `--max-sensitivity`, `--today`, `--json` | [Claims and captures](claims.md) |
| `outcome create` | Preview a declared metric and persist its unchanged reviewed input | `--root`, `--input`, `--owner`, `--title`, `--today`, `--write`, `--expect-hash`, `--json` | [Outcomes](outcomes.md) |
| `outcome list` | List visible restricted outcome declarations | `--root`, `--max-sensitivity`, `--json` | [Outcomes](outcomes.md) |
| `outcome show <O-NNN>` | Read one outcome declaration within the granted view | `--root`, `--max-sensitivity`, `--json` | [Outcomes](outcomes.md) |
| `outcome verify <O-NNN>` | Check historical sample pins and anchors; no numeric or causal validation | `--root`, `--max-sensitivity`, `--today`, `--json` | [Outcomes](outcomes.md) |
| `knowledge view` | Project five typed object kinds within an explicit sensitivity ceiling | `--root`, `--max-sensitivity`, `--json` | [Knowledge v2](knowledge-v2.md) |
| `knowledge downgrade-check` | Assess claim-related downgrade risk for the 0.3.4 client | `--root`, `--json` | [Knowledge v2](knowledge-v2.md#downgrade-and-recovery) |
| `knowledge bundle` | Preview or create a private raw-byte migration bundle outside the vault | `--root`, `--private`, `--output`, `--write`, `--expect-hash`, `--json` | [Knowledge v2](knowledge-v2.md) |
| `knowledge restore <bundle>` | Preview or restore validated source bytes into a new directory without Git history | `--into`, `--write`, `--expect-hash`, `--json` | [Knowledge v2](knowledge-v2.md) |
| `context <target>` | Build a bounded context pack for one record; a note over the `--max-chars` budget starts with its body, not its front matter | `--max-chars`, `--no-body`, `--json`, `--root` | [How-to](guide.md#hand-bounded-context-to-an-agent) |
| `pack [targets…]` | Build a budgeted multi-record bundle for an agent | `--query`, `--max-docs`, `--max-chars`, `--canonical-only`, `--format`, `--for`, `--json`, `--root` | [How-to](guide.md#hand-bounded-context-to-an-agent) |
| `graph` | Export typed relations as JSON, DOT, Mermaid or Obsidian-style JSON | `--format`, `--canonical-only`, `--output`, `--json`, `--root` | [How-to](guide.md#hand-bounded-context-to-an-agent) |
| `backlinks <target>` | List what links to a note, decision or evidence ID | `--json`, `--root` | [Obsidian](obsidian.md#graph-view-and-whykits-graph) |
| `impact <target>` | Show what depends on evidence, a decision or a document | `--json`, `--root` | [How-to](guide.md#retire-evidence) |
| `connect` | Print the read-only MCP configuration for an agent host and preview the decision-checking block for a code repository's `AGENTS.md` or `CLAUDE.md`; `--write` adds or refreshes only that marked block | `--host`, `--repo`, `--max-sensitivity`, `--write`, `--json`, `--root` | [Agents](agents.md) |
| `install-hooks` | Install a pre-commit hook that runs the `local` profile | `--force`, `--root` | [CI](ci.md#local-hooks) |
| `explorer-index` | Export a public Explorer index, or explicit private diagnostics/index (always JSON) | `--today`, `--private`, `--publication-preview`, `--json`, `--root` | [Classification](data-classification.md#public-exports) |
| `serve [vault]` | Run the optional Explorer from a source checkout; an installed copy names the checkout it came from, or the source to clone | `--root`, `--host`, `--port`, `--allow-sensitive-network` | [How-to](guide.md#browse-the-vault-in-the-explorer) |
| `lsp` | Run the read-only language server over stdio, for editors: lint diagnostics, wikilink and ID completion, hover, go-to-definition and document links | `--root`, `--debounce`, `--today`, `--stdio` | [Editors](editors.md) |
| `completion <shell>` | Print a `bash`, `zsh` or `fish` completion script | | `eval "$(whykit completion zsh)"` |
| `policy` | Show the effective repository policy | `--json`, `--root` | [Configuration](configuration.md) |
| `rules [code]` | List the lint rules, or explain one; with a vault, its custom rules and overrides too | `--json`, `--markdown`, `--root` | [Rules](rules.md), [Team rules](configuration.md#team-rules) |
| `doctor` | Check prerequisites, integrity and review hygiene | `--today`, `--json`, `--root` | [Troubleshooting](troubleshooting.md) |
| `recover` | Finish interrupted READY transactions and collect completed or old pre-READY journals under the mutation lock | `--root`, `--json` | [Recovery](security-model.md#transaction-reads-and-recovery) |

## `whykit-mcp`

The optional read-only MCP server is a separate command, installed with the
`mcp` extra: `whykit-mcp --root DIR [--max-sensitivity LABEL]
[--watch-interval SECONDS] [--http [--host HOST] [--port PORT] [--token-file PATH]]`.
It speaks stdio unless `--http` is given. See the [MCP server guide](mcp.md).

## Exit codes

| Code | Means |
|---|---|
| `0` | Success: no errors (and no warnings, under `--strict` or a strict profile) |
| `1` | The command ran and found a problem: findings that should fail a build, rewritten history, a missing target |
| `2` | The command could not run as asked: no vault, invalid configuration or input, a refused path, an unreadable Git baseline |
| `70` | WhyKit crashed: a bug, not a problem with the vault or the job (error code `internal_error`) |
| `130` | Interrupted (Ctrl-C) |

[Automation](automation.md#error-codes) maps every error code to its exit code.
