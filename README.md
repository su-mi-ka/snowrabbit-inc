# Snowrabbit.inc

**Agents manage agents. You only see what your escalation rules let through.**

Starting seats, retiring them, moving a person to a fresh seat and knowing who should get which piece of work is the orchestrator's job — not yours. Agents write to *people* ("send this to Builder"), the board finds that person's current seat, checks the chain of command, stamps the message and keeps a ledger. Anything that wants your attention goes through one rule file that decides, the same way every time, whether it reaches you now, waits for the digest, or is only recorded — and says why.

![Team overview](docs/images/orchestration-desktop-en.png)

## Why

Multi-agent setups get dismissed because a human ends up babysitting individual agents: which window is the reviewer in today, did the builder's message reach the new seat, why am I reading forty "done" notes. Snowrabbit.inc moves that bookkeeping into the orchestrator and gives the human a calm, phone-first board.

## Try it in ten seconds

Python 3.13 or newer, nothing to install. Clone this repository, then from its folder:

```bash
python -m paseo_mobile --demo
```

Open http://127.0.0.1:8787/ . The demo runs a built-in sample company (Coordinator, Builder, Reviewer, Verifier, Helper) in memory: the seat waiting for permission shows up as urgent, the rest is calm. Nothing leaves the process.

## What it does

| | |
|---|---|
| **People, not seats** | One row per person in your org chart (`GET /api/roster`): current seat (newest running, else newest), status, the last thing they said, what they are responsible for, and who they may write to. Duplicate seats are flagged and seat history is kept. |
| **Direct box** | Seat-to-seat messages addressed by person (`POST /api/directbox/send`). Allowed: same level, your manager, your reports, and your manager's manager when that is the coordinator. Everything else is refused and recorded. A message for a person with no seat waits in a tray. One append-only ledger (`GET /api/directbox`). |
| **Escalation rules** | Every report, permission wait and agent request passes one gate that reads `config/escalation.json` and returns `urgent`, `batch` or `drop`, with the rule id and the reason (`GET /api/escalations`). First matching rule wins; the same input always gives the same answer. Agents can only *ask*: they cannot claim to be an error or a permission wait. |
| **Server-side stamps** | Identity comes from the seat token and the org chart, never from the message body. Stamp-looking lines inside a body are stripped. |
| **Phone-first board** | A PWA (and a small Android wrapper in `android/`) with login, reports, handoffs and the team overview. |

## Connect your agents

Today the board talks to agents through the Paseo CLI (`paseo ls`, `paseo send`, ...). That runtime is one adapter (`paseo_mobile/cli.py`); the demo runtime (`paseo_mobile/demo.py`) shows the small surface another runtime needs.

1. Copy the example chart and rename the seats to yours (the copy stays out of git):
   ```bash
   cp config/org-chart.example.json config/org-chart.json
   ```
2. Optional non-secret settings go in `.env` (see `config/env.example`). Secrets only ever come from the real environment.
3. Start the board:
   ```bash
   DASHBOARD_PASSWORD=... python -m paseo_mobile      # Windows: set DASHBOARD_PASSWORD=... then start.cmd
   ```
4. Give each agent a seat token so it can use the direct box and ask for escalation:
   ```bash
   python -m paseo_mobile seat-token builder
   ```
   The agent sends `Authorization: Bearer <token>` with `POST /api/directbox/send {"to": "reviewer", "body": "..."}` or `POST /api/escalate {"title": "...", "body": "..."}`.

## Configuration

| File / variable | What it is |
|---|---|
| `config/org-chart.example.json` → `config/org-chart.json` | Your chain of command (`ORG_CHART` to point elsewhere). One human `ceo` at the top. |
| `config/escalation.json` | What reaches you: `urgent` / `batch` / `drop`, with conditions on `kind`, `via`, `from`, `fromRole`, `fromKind`, `outcome`, `textAny`, `textNone`. The shipped rules drop nothing. `ESCALATION_RULES` to use another file. |
| `config/harness-agents.example.json` → `config/harness-agents.json` | Which seats carry a harness badge. |
| `config/brand.json` | App name and brand fields. |
| `DASHBOARD_PASSWORD` | Required, unless `DASHBOARD_AUTH=off` on localhost. |
| `WORKBENCH_ROOT` | Optional shared work folder; its Paseo workspace is found automatically (`PASEO_WORKSPACE_ID` pins one). |
| `DIRECTBOX_LEDGER`, `DIRECTBOX_TRAY`, `ESCALATION_LOG` | Where the ledgers live (default `~/.config/grok-inc/`). |

All variables are listed in `config/env.example`. The English operator guide is `docs/README.en.md`.

## Tests

```bash
python -m unittest discover -s tests
python tools/release_audit.py --repo --strict    # no private names anywhere in the repository
```

A few UI checks need Node, Edge or Playwright and skip themselves when those are missing.

## License

MIT — see [LICENSE](LICENSE).

---

### 日本語で一言

人が個体（席）を管理しないための土台です。宛先は「人」で書けば今の席へ届き、人（代表）に上がるのは上申の規則（`config/escalation.json`）が決めた物だけ。`python -m paseo_mobile --demo` で、見本の会社が手元で動きます。
