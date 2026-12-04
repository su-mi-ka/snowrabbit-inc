# grok.inc (working name)

A phone dashboard for a team of AI agents running on Paseo. By SnowRabbit Works. Author and seller: SnowRabbit.

The official Paseo apps (desktop, iOS, Android, app.paseo.sh, and the daemon's web UI) give you one agent at a time. grok.inc does not replace them. It adds the view of the whole team: everyone on one screen, the shared workbench, a decision queue, and hand-offs from one agent to another in one or two taps.

## What it does

- Shows every agent as the same kind of card, with the same actions: details, send a message, stop, hand off.
- Marks agents that run with a harness (set in config/harness-agents.json, copied from config/harness-agents.example.json) and adds what Paseo can tell about them: mode, last update, capabilities.
- Shows idle agents as "resting", not stopped. An agent the config expects but Paseo cannot see gets a "not found" card with no actions.
- Home screen ("Now"): the chain of command, what needs you (decisions, permission requests, missing agents, review inbox), and all agents.
- Workbench tab: workbench status, the review inbox, PROGRESS notes, and the decision queue (results/DECISIONS_FOR_FIO.md). Approve or send back a decision from your phone; only that item's lines are rewritten, and other teams' sections stay untouched.
- Hand-offs: pass an agent's last output to another agent. Each hand-off carries a two-line header saying who sent it, from where, whether a human or an AI wrote it, and how sender and receiver are related. The server fills those fields in from the org chart and strips any header pasted into the body.
- Org chart (config/org-chart.example.json; copy it to config/org-chart.json, which stays out of git, and rename the seats): hand-offs between agents on the same level, or one level up or down, can go automatically. Skipping two or more levels always asks first. Anything that needs the owner goes to the decision queue, not to an agent.
- Approving, sending back, messaging and stopping always ask for confirmation.
- Optional Io card: with IO_STATE_DIRS set, the Workbench tab shows an Io instance's health, jobs that need attention, and its last heartbeat. Read-only, and it never shows job contents (see docs/IO_BUNDLE_SCREEN.md).
- Japanese and English (JA / EN, top right; the phone remembers the choice).
- Installable as a home-screen app (PWA). Respects reduced-motion settings.

## Run it

Run the server on the same Windows machine as the Paseo daemon. It reaches Paseo over loopback and reads the workbench files directly. Only Tailscale is exposed.

1. Put this folder at apps/paseo-mobile inside your workbench and open Command Prompt or PowerShell.
2. Keep the sign-in password in an environment variable only, never in a file:

```bat
set WORKBENCH_ROOT=C:\path\to\your\workbench
set BIND=127.0.0.1
set PORT=8787
set DASHBOARD_PASSWORD=(your password)
cd /d %WORKBENCH_ROOT%\apps\paseo-mobile
python -m paseo_mobile
```

   Or set DASHBOARD_PASSWORD (and WORKBENCH_ROOT if needed) and run start.cmd.
3. Install Tailscale on this machine and on your phone, on the same tailnet.
4. On this machine: `tailscale serve --bg http://127.0.0.1:8787`
5. Open the https://….ts.net/ address it prints on your phone, sign in, and add it to the home screen.

Your phone's browser never receives the Paseo password or pairing key; they stay in the server's environment.

## Settings (environment variables)

- BIND, PORT: where the server listens. With DASHBOARD_AUTH=off the server refuses any BIND other than 127.0.0.1, localhost or ::1.
- DASHBOARD_PASSWORD: the sign-in password. DASHBOARD_SESSION_SECRET: optional fixed key for signing sign-in sessions; if unset, a new random key is made at each start, so phones sign in again after a restart.
- DASHBOARD_AUTH=off: loopback-only trial runs without sign-in.
- DASHBOARD_USER: optional sign-in username (default: snowrabbit).

## Connection and viewing tools

The connection strip shows the last received time and request duration. Expand it
to reconnect immediately or switch between compact and comfortable cards. A lost
connection keeps the last usable roster visible; updates retry automatically and
resume when the app returns to the foreground. Messages are never auto-resubmitted.
Use the star on a seat and the Pinned filter to keep frequently used people nearby.
Pins follow the person across seat changes and are saved on this device only.
- DRY_RUN_ACTIONS=1: try the buttons without really sending, stopping or writing decisions.
- PASEO_HOST, PASEO_PASSWORD: only when Paseo runs on another machine (pairing URL through the relay). Leave them empty to use the local daemon.
- PASEO_BIN: path to the paseo command (a Windows service often has no npm on PATH; point it at paseo.cmd).
- WORKBENCH_ROOT, PASEO_WORKSPACE_ID: the workbench folder and its Paseo workspace.
- HARNESS_CONFIG, ORG_CHART: other config files, if you move them.
- DECIDED_BY: the name written into the decision queue when you approve or send back.
- GROKINC_TOKEN_FILE: seat tokens for Grok Bot agents. Keep this file outside the repo; the server makes it readable by your user only.
- IO_STATE_DIRS: Io state folders for the Io card (several: ; on Windows, : elsewhere).
- GROKINC_PRESENCE_FILE: optional JSON file (keep it outside the repo) that tells the board when a seat is really working although Paseo shows it idle, for example an inbox-style seat. Per org-chart id it can name a probe command that prints busy, idle or down; workbench workers with an open run or a claimed job; Paseo terminal name prefixes whose output changed in the last 10 minutes; and workbench paths ("files": paths and exclude) whose files changed in the last 10 minutes, for bots that work through their own executor. The agent's detail then shows that terminal or the recently changed files (liveLog). The same file may list "queues": folders whose top-level files are messages still waiting for someone (name, title, dir, glob, owner); the board only reads names and times, shows how many wait, and puts a queue whose oldest message waited more than 10 minutes on the Now screen. Each named agent's card also carries its seat history (every seat it has had, archived ones included). These signals only ever turn a card to running; without the file nothing changes. See paseo_mobile/presence.py.
- GROKINC_REPORTS_FILE: where completion reports are kept (default ~/.config/grok-inc/reports.json; keep it outside the repo). When an agent finishes a turn with a final answer, the board files a report that stays unread until you read it. Inbox-style seats configured for presence are not reported.
- DIRECTBOX_LEDGER: the direct-box ledger, one JSON line per message delivered or refused (default ~/.config/grok-inc/directbox.jsonl). Agents write to a person (POST /api/directbox/send with their seat token); the board finds that person's current seat.
- DIRECTBOX_TRAY: where a message waits when its person has no seat (default ~/.config/grok-inc/directbox-tray, one folder per person).
- ESCALATION_RULES: the rule file that decides what reaches you: urgent, batch or drop (default config/escalation.json, which drops nothing).
- ESCALATION_LOG: every escalation decision with its rule and reason (default ~/.config/grok-inc/escalations.jsonl). GET /api/escalations lists what is open.
- GROKINC_PASEO_MCP_URL, GROKINC_PASEO_MCP_PASSWORD: optional. With both set, an agent's model and thinking level can be switched from its detail (the Paseo CLI lists the choices but cannot change them; the daemon can). Keep the password in the environment only. The desk file (GROKINC_PRESENCE_FILE) may add "engineHook": a command run after a named agent's switch so the choice also holds for its next seat.

Files: config/brand.json (app name, brand, author, seller; rename here only), config/org-chart.example.json (your copy: config/org-chart.json), config/harness-agents.example.json, assets/avatars/<id>.png, config/env.example.

## Tests

While working: `python tools/test_changed.py` runs the tests for the files you changed. Before delivery: `python tools/test_changed.py --all`. Real-machine checks: `python tools/io_smoke.py` (a real server on loopback) and `python tools/io_card_visual.py` (phone-width screenshot with Edge, Windows).
