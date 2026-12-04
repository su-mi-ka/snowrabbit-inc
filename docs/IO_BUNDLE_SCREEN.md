# Io + grok.inc bundle: what the board shows

SnowRabbit Works. Author and seller: SnowRabbit.

This note is for the Io product page (the "Io + grok.inc bundle (proposal)" section of results/io-system/PRESENTATION.md). It lists exactly what the grok.inc board shows about an Io instance, so the page claims nothing the app does not do.

## Setup

Set IO_STATE_DIRS to the Io state folder (several folders: separate them with ; on Windows, : elsewhere). If it is not set, the board shows no Io card.

## The Io card (Workbench tab)

One card per state folder, labelled with the folder name. It shows:

- Health: ok, attention, stale (no heartbeat for 2 hours by default), or not_found (the folder or its files are missing).
- How many jobs need attention (failed or interrupted).
- Job counts by state, for states that are not zero: queued, running, completed, failed, interrupted, cancelled.
- The time of the last heartbeat, and any scheduled task whose last run failed.
- The 5 most recent jobs: the first 8 characters of the id, the kind, and the state.

The card is available in Japanese and English.

## What it never does

- It only reads data/jobs.json and logs/heartbeat.jsonl. It never writes to the Io folder and never starts or stops Io.
- It never shows job payloads, job results, or error text. Customer data stays on the customer's machine.
- The card's API (GET /api/io) needs a signed-in session.

## Suggested product-page lines

- "See your Io job queue and heartbeat on your phone with grok.inc: health at a glance, jobs that need attention, and the last five jobs."
- "Read-only: grok.inc never changes your Io data and never shows job contents."
