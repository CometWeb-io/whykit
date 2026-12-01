# What to expect from WhyKit

For users of the published [WhyKit 0.5.1](https://pypi.org/project/whykit/0.5.1/),
use `whykit trace --decision D-001`. Run `whykit --version` to identify your
client. Positional `trace D-001`, the MCP `query`
ranking parameter and its suggestions, `init --profile gtm` and
`affected --compare-to` are available in the development checkout.
See the [changelog](../CHANGELOG.md) for what ships in each version.

New to WhyKit? Start with the first three rows: the vault and its checks,
`whykit affected`, and `whykit connect`. The rest is optional and can wait.

| Area | Status | What to rely on and what remains outside the promise |
|---|---|---|
| Markdown vault, evidence, decisions, trace, lint, review, history and recovery | Core | The existing 0.3.4 workflows are the starting point. Back up and test your own vault and automation before upgrading; see [upgrade and recovery](migration-0.4.md). Checks report structure and declared links, not whether evidence or conclusions are true. |
| `applies_to` scopes and `whykit affected` (CLI, `--adr`, MCP tool, Action input) | Preview | Matches files to decisions by declared path patterns and checks the same premises as preflight. Scopes inferred from plain ADRs are a heuristic and say so. Path matching is not semantic: a change can contradict a decision in a file outside its scope, or comply while inside it. Local cited paths and configured watch terms can also flag changes in the code repository. Missing links and unobserved evidence changes can leave decisions out. See [affected decisions](affected.md). |
| `whykit connect` agent setup | Core | Prints host configuration and writes only its own marked block in `AGENTS.md` or `CLAUDE.md`. The block asks an agent to check decisions; it cannot force one to. Pair it with the history gate in CI. See [connect your AI agents](agents.md). |
| Sensitivity filtering, public export, Explorer and read-only MCP | Core with explicit boundaries | Filters limit returned data; they are not authentication, authorization or an operating-system access control. Incorrectly labelled information may be exposed. Review an export before publishing and protect the source vault. |
| Captures, claims, source observations, outcomes and knowledge v2 | Preview | These are explicitly created or requested records and views. Matching bytes do not authenticate a source, establish truth or prove currentness. Older clients cannot evaluate the new contracts; see [claims](claims.md), [outcomes](outcomes.md) and [knowledge v2](knowledge-v2.md). |
| Private knowledge bundle and restore | Preview; supported POSIX hosts only | A bundle contains raw data, is not encrypted, excludes Git history and trusted baselines, and restore is not globally atomic. Unsupported hosts, including native Windows, refuse these operations. Keep a separately verified backup of the vault and its Git history. |
| Compiled context, dependency graph and temporal graph | Preview | Scope, byte budgets, graph limits, declared validity and truncation matter. A digest or explanation is not source authenticity, permission to act or proof that every relevant dependency was declared. |
| CLI BM25 retrieval | Opt-in preview | Substring matching remains the default. The available synthetic examples do not establish better answers or real-world relevance. See [retrieval](retrieval.md). |
| Hybrid retrieval | Experimental and opt-in | Graph and ranking limits can truncate results; existing benchmarks do not establish a production performance or quality advantage. It does not change the default search. |
| Offline evaluator, agent preflight, local workspace and saved GitHub import | Preview | The evaluator scores supplied responses; it does not establish model accuracy or source truth. Preflight checks declared inputs and does not authorize execution or find omitted decisions. Workspace status is not a cross-vault transaction. Import consumes saved, untrusted payloads; it does not fetch or authenticate provider state. |

Machine-readable formats have their own documented version and exit-code rules;
see the [automation contract](automation.md). The labels above do not add a new
compatibility guarantee for preview formats. WhyKit does not provide enterprise
RBAC, authenticated reviewers, autonomous approvals or a compliance
certification. No independent deployment or model-quality result is implied by
the alpha label.
