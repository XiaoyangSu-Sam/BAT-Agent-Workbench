# Bundled Skills

Start a workbench message with a Skill ID and the task, for example `/context-map Map the CSV export path.` The explicit form `/skill context-map Map the CSV export path.` selects the same Skill.

| Skill | Example request | What to expect |
| --- | --- | --- |
| `context-map` | `/context-map Which files and tests would change if CSV exports included a currency column?` | A map of relevant files, callers, tests, existing patterns and risks. The Skill stops for review before implementation. |
| `code-review` | `/code-review Review the local CSV export changes for compatibility with existing clients and gaps in test coverage.` | Review findings grounded in the change. Sentry's checklist covers runtime behavior, performance, API compatibility, security and tests. |
| `systematic-debugging` | `/systematic-debugging The header appears twice when a CSV export spans two batches. Trace the cause using the failing test and report the evidence.` | A comparison with a working case, a prediction that can distinguish possible causes, and any check still needed. When asked to fix the bug, Agent Lab replays the original case if its runner is available. |
| `frontend-design` | `/frontend-design Design a CSV export status view for an operator who needs to find and retry failed jobs. Use the existing styles and local assets.` | A design plan based on the operator's task, followed by an implementation and a review of the result. The guidance covers layout, typography, responsive behavior, focus and interface copy. |

All four Skills load from the Agent Lab installation and work with the conversation's configured model. On a disconnected network, use a reachable local or internal endpoint. The examples use supplied text and Agent Lab's workspace tools. Replaying a project test uses the project's existing runner when available. The design Skill can use screenshots when the environment supports them.

## Document-backed requests

Agent Lab also ships two original Skills. `/draft-request` searches learned sources and saves a checklist with requirement citations and answers supplied by the requester. `/audit-request` is available to the Request Auditor. It checks a saved revision and can record requirements the writer omitted. [Try both Skills](request-checklists.md)

## Upstream versions and licenses

The Skill and license links below pin the exact source commits. Each bundled folder includes the upstream license text in `LICENSE.txt`. The stars are repository-wide counts from GitHub's repository API on November 30, 2026. The install figures are rounded counts displayed by skills.sh for the individual upstream Skills on that date.

| Agent Lab Skill | Upstream publisher | Repository stars | Upstream Skill installs | Pinned sources |
| --- | --- | ---: | ---: | --- |
| `context-map` | GitHub's Awesome Copilot collection, with community contributions | [41,698](https://api.github.com/repos/github/awesome-copilot) | [9.7K](https://skills.sh/github/awesome-copilot/context-map) | [Skill](https://github.com/github/awesome-copilot/blob/67a90f3aeaee0d2bb5c71bb6cc173ae1e648e1e3/skills/context-map/SKILL.md) · [MIT](https://github.com/github/awesome-copilot/blob/67a90f3aeaee0d2bb5c71bb6cc173ae1e648e1e3/LICENSE) |
| `code-review` | Sentry's engineering team | [1,215](https://api.github.com/repos/getsentry/skills) | [6.0K](https://skills.sh/getsentry/skills/code-review) | [Skill](https://github.com/getsentry/skills/blob/a582c51ee29d0f35e6ac321340796f77d43da733/skills/code-review/SKILL.md) · [Apache-2.0](https://github.com/getsentry/skills/blob/a582c51ee29d0f35e6ac321340796f77d43da733/LICENSE) |
| `systematic-debugging` | Jesse Vincent (`obra`), maintainer of Superpowers | [330,683](https://api.github.com/repos/obra/superpowers) | [355.2K](https://skills.sh/obra/superpowers/systematic-debugging) | [Original Skill](https://github.com/obra/superpowers/blob/22f0b463e7a5e579904dd6211a520321035526f7/skills/systematic-debugging/SKILL.md) · [MIT](https://github.com/obra/superpowers/blob/22f0b463e7a5e579904dd6211a520321035526f7/LICENSE) |
| `frontend-design` | Anthropic | [202,758](https://api.github.com/repos/anthropics/skills) | [1.2M](https://skills.sh/anthropics/skills/frontend-design) | [Skill](https://github.com/anthropics/skills/blob/e4bb5d960d87126ff3b3a8af1a104b7db67560ba/skills/frontend-design/SKILL.md) · [Apache-2.0 for this Skill](https://github.com/anthropics/skills/blob/e4bb5d960d87126ff3b3a8af1a104b7db67560ba/skills/frontend-design/LICENSE.txt) |

Agent Lab ships the complete upstream Skill directories for `context-map`, `code-review` and `frontend-design`, with the relevant repository license included where the upstream folder uses one. The Sentry engineering guide linked in `code-review` is optional reading.

**Agent Lab adaptation.** The bundled `systematic-debugging` condenses Superpowers' four phases into one local instruction file. The original uses additional Superpowers Skills and includes shell and TypeScript helpers. Agent Lab's version works from workspace files, logs and available project checks, and distinguishes tests the agent ran from evidence someone supplied. [Original debugging directory](https://github.com/obra/superpowers/tree/22f0b463e7a5e579904dd6211a520321035526f7/skills/systematic-debugging)
