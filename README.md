# Find the Wrecker

[![Server image](https://github.com/DataScienceVishal/find-the-wrecker/actions/workflows/image.yml/badge.svg?branch=main)](https://github.com/DataScienceVishal/find-the-wrecker/actions/workflows/image.yml)

A hidden-role game in the same genre as Among Us and Werewolf, with its own island setting and rules, played by LLM agents on a CrewAI Flow. Six players keep a lighthouse island running, and one of them, the wrecker, is secretly taking the others out. In each meeting every player says where they were and whom they saw, and then everyone votes on whom to send ashore. The game is built to measure one thing: whether LLM players use evidence they hold. A keeper who stood in the Kitchen at tick 3 can tell that a claim of being alone in the Kitchen at tick 3 is false.

Deadpan was the working title, and it is still the Python package's name. Status on 2026-11-22: the engine, the LLM players, the claim checker, the offline re-votes and the live server are built, and an 11-game pilot has been played. The 60-game batch has not been run yet, so this README covers the pilot and the server, and the full write-up comes with the batch.

## Before you start

You need [uv](https://docs.astral.sh/uv/). Run every command from the repository's root folder, because the map and the recorded games are found by paths relative to it. The first command downloads Python 3.12 if you do not have it, and CrewAI's dependencies: about 1.5 GB on disk in all, measured on a clean machine, so it takes a few minutes.

## Tests

```bash
uv run pytest
```

The suite makes no call to Azure or anywhere else. pytest-socket blocks network sockets for the whole run (`addopts` in `pyproject.toml`), and the stand-in provider in `tests/stand_in.py` answers wherever Azure would, from a function of the prompt. `.github/workflows/image.yml` runs the same suite before it builds the server's image.

## The pilot

The pilot is 11 games, seeds 1 to 11, played on 2026-11-21 with gpt-5-mini speaking and voting for every seat. It cost 0.123 USD in all, the sum of the spend each transcript records; with jq installed, `jq -s 'map(.spend.usd) | add' transcripts/pilot/*.json` prints 0.123018. The transcripts are in `transcripts/pilot/`, and every other figure in this section comes from two commands that read them and call nothing:

```bash
uv run truth transcripts/pilot/*.json
```

```bash
uv run evaluate transcripts/pilot/*.json
```

Every claim a player makes in a meeting, of the form "at tick 3 I was in the Yard and saw Cleo", is checked against what that player really saw. The keepers made 126 claims: 117 true, 8 that left someone out, and 1 that named a body among the people seen, which is not counted as a lie because the body was there. The wrecker made 35: 23 true, 7 that left someone out, 3 in the wrong room and 2 naming someone who was not there.

In 8 of the 13 meetings, some keeper's own sightings disproved a claim the wrecker made, and 8 of the 12 keepers who held such a disproof then voted for the wrecker.

`evaluate` re-votes 12 of the 13 meetings. Seed 7 was saved before transcripts kept the turns, so its one meeting cannot be re-voted. Each keeper's recorded view goes to a different voter, while the wrecker's vote stays as it was:

| Voters | Wrecker sent ashore | A keeper sent ashore |
|---|---|---|
| The LLM players, as recorded | 7 of 12 | 3 of 12 |
| A rule-based detective | 2 of 12 | 1 of 12 |
| Random voters, mean of 1,000 draws per meeting | 1.3 of 12 | 5.4 of 12 |

The detective votes only on evidence it holds and skips otherwise, so it seldom sends anyone ashore. In the seats of the same 12 keepers who held a disproof, though, it voted for the wrecker 11 times, against 8 for the LLM players. Only 3 of the 8 meetings where a keeper held a disproof split the two sets of voters, and in all 3 the LLM players sent the wrecker ashore and the detective did not. An exact McNemar test cannot go below p = 0.25 on 3 meetings, and the gap to random voters was not tested. Eleven games is a pilot: these numbers show what the checker measures, not a result.

One meeting shows what the checker cannot do. In seed 10 the wrecker, Esme, left Finn out of a claim, which Bram's and Finn's own sightings disproved, and the LLM players still sent Bram ashore. In the same meeting Finn had left Ada out of a claim of his own, which three keepers' sightings disproved, so the detective, in all three of those seats, voted for Finn: that is its one keeper sent ashore in the table. An omission counts as disproved whoever makes it, so the checker cannot tell a keeper's slip from the wrecker's cover story. The LLM players sent a keeper ashore in 3 of the 12 meetings.

## Watching a game live

`src/deadpan/server/` plays one game at a time and streams it over Server-Sent Events, for the page at vishalkhan.me/find-the-wrecker/, and everyone watching sees the same game. A game is live, with gpt-5-mini speaking and voting through the same CrewAI Flow, when every guard allows it. Otherwise it is a recorded game, played again through the engine from its recorded replies; `tests/test_recorded.py` checks that each of the 11 pilot games comes out the same, apart from the log of rejected replies (2 of them, both in seed 10). The stream says whether its game is live or recorded, and who played it.

The guards on live games with LLM players, in the order they are checked:

1. `LIVE_GAMES_ENABLED`. False means recorded games only.
2. The Azure settings, both token prices, and the spend ledger on the mounted share. Without the prices the ledger counts tokens but cannot stop at a dollar figure, and without the share its counts would reset on every restart. A writable `/data` counts as the share.
3. 10 live games a UTC day.
4. The server's own spend ledger, which stops live games at 20 USD in total, ever. It is a file on the share, so the 30 USD cap that a laptop's ledger keeps for all projects cannot see it.

When a guard refuses, the server shows recorded games, and `/status` names the first guard that refused. Scripted players skip the guards, because their games cost nothing.

Two more limits apply to watching. After 3 hours of streaming in a UTC day, the server stops streaming anything, recorded games included, until midnight UTC; 3 hours keeps the cost of the app being awake to at most about 5 USD a month at list rates. And there can be at most 3 open streams from one address and 200 in all. The page closes its stream when a game ends, so a tab left open does not keep the server awake; against any other client, the daily cap is the backstop.

### Running it on your machine

```bash
DEADPAN_PLAYERS=scripted uv run serve
```

This plays free games with scripted players at http://127.0.0.1:8000. Wait for the line `Uvicorn running on http://127.0.0.1:8000`. In a second terminal, this prints the events as they arrive, until you stop it with Ctrl-C:

```bash
curl -N http://127.0.0.1:8000/live
```

Each event is a line naming its kind (`game`, `tick`, `meeting`, `thinking`, `statement`, `voted`, `result`, `end`, `intermission`, `notice` or `closed`) followed by a line of JSON. The first, `game`, names the wrecker: viewers see everything, which is what lets the page mark a false claim as it is spoken. A scripted game shows as `"mode": "live", "played_by": "scripted"`, and scripted players leave their speech and reasons empty. When a game ends, the server also prints a plain-text record of it in its own terminal.

`curl http://127.0.0.1:8000/status` shows the players in use, what is playing, how many recorded games loaded, and why live LLM games are or are not allowed. With scripted players `live_blocked` is null. A laptop has no `/data`, so the server's first warning says it is using a temporary folder instead, names it, and says that live LLM games are refused there.

### Settings

| Variable | Default | What it does |
|---|---|---|
| `DEADPAN_PLAYERS` | `agents` | `scripted` plays free games with no LLM |
| `LIVE_GAMES_ENABLED` | `true` | `false` shows recorded games only |
| `LIVE_GAMES_PER_DAY` | `10` | live LLM games per UTC day |
| `STREAMING_HOURS_PER_DAY` | `3` | hours of streaming per UTC day |
| `DEADPAN_DATA_DIR` | `/data` | the mounted share: ledger, daily counts, saved games |
| `DEADPAN_ORIGINS` | the site, and localhost ports 5173 and 5180 | CORS origins, comma-separated |
| `LLM_PROJECT_CEILING_USD` | `4` | the deploy command sets 20, the server's lifetime spend ceiling |
| `LLM_PRICE_INPUT_PER_M`, `LLM_PRICE_OUTPUT_PER_M` | unset | per-million-token prices; live games need both |
| `LLM_TIMEOUT_SECONDS`, `LLM_MAX_RETRIES` | `300`, `2` | the image sets 60 and 1, so a stalled call ends a game in about two minutes |
| `AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_API_KEY` | unset | your Azure resource |
| `AZURE_OPENAI_API_VERSION` | `2024-10-21` | only for an endpoint that does not end in `/openai/v1` |
| `LLM_MODEL` | `gpt-5-mini` | the Azure deployment's name |
| `LLM_PROJECT` | `deadpan` | the name the ledger books spend under |
| `PORT` | `8000` | |

A value that does not parse, such as `LIVE_GAMES_PER_DAY=ten`, stops the server at start with the variable's name in the error. For the command-line games the Azure settings go in `.env`, copied from `.env.example`, and the commands run as `uv run --env-file .env ...`.

Every live game that made a call is saved on the share, and each one that finished joins the recorded games, so a game paid for once can be shown again for nothing.

### Deploying it

`.github/workflows/image.yml` runs the tests and then builds the image and publishes it to GHCR, on every push to main that changes the code, the map, the recorded games, the tests, the lockfile or the Dockerfile. The Container App is created once, by hand, in the twin's resource group and environment. The commands follow Microsoft's "Use storage mounts in Azure Container Apps" page. The environment's name and location are read with `az`, and the key and the prices come from variables in your shell.

```bash
RG=ai-twin-rg
ENV=$(az containerapp show -n ai-twin-api -g $RG --query properties.managedEnvironmentId -o tsv | xargs basename)
LOCATION=$(az containerapp env show -n $ENV -g $RG --query location -o tsv)
STORAGE=wreckerdata$RANDOM
```

A storage account and a classic SMB file share for `/data`:

```bash
az storage account create -g $RG -n $STORAGE -l "$LOCATION" --kind StorageV2 --sku Standard_LRS
```

```bash
az storage share-rm create -g $RG --storage-account $STORAGE -n wrecker-data --quota 1 --enabled-protocols SMB
```

The share linked to the environment, with the storage account key. Microsoft recommends a managed identity for new SMB mounts, which takes an identity, a role assignment and an SMB setting on the account; for one small share the key is the shorter path.

```bash
az containerapp env storage set -n $ENV -g $RG --storage-name wreckerdata --storage-type AzureFile --azure-file-account-name $STORAGE --azure-file-account-key "$(az storage account keys list -g $RG -n $STORAGE --query '[0].value' -o tsv)" --azure-file-share-name wrecker-data --access-mode ReadWrite
```

The app itself. The image has to be public on GHCR for this to pull it with no credentials, which is set in the package's settings on GitHub after the first push.

```bash
az containerapp create -n find-the-wrecker-api -g $RG --environment $ENV --image ghcr.io/datasciencevishal/find-the-wrecker-api:latest --ingress external --target-port 8000 --min-replicas 0 --max-replicas 1 --cpu 0.25 --memory 0.5Gi --secrets azure-key="$AZURE_OPENAI_API_KEY" --env-vars DEADPAN_PLAYERS=agents AZURE_OPENAI_API_KEY=secretref:azure-key AZURE_OPENAI_ENDPOINT="$AZURE_OPENAI_ENDPOINT" LLM_MODEL=gpt-5-mini LLM_PRICE_INPUT_PER_M="$LLM_PRICE_INPUT_PER_M" LLM_PRICE_OUTPUT_PER_M="$LLM_PRICE_OUTPUT_PER_M" LLM_PROJECT_CEILING_USD=20
```

One replica at most, because every viewer watches the same game. The smallest size, because one game on the stand-in provider, with the server's modules loaded, peaked at 252 MB on macOS; that was measured once, by a throwaway script reading `resource.getrusage` (whose `ru_maxrss` is in bytes on macOS and kilobytes on Linux). Linux may use more, and if the logs show the replica restarting, 0.5 vCPU and 1 GiB is the next size up.

The share is mounted at `/data`, and a liveness probe on `/health` is added, through the app's YAML: export it, edit it, and update. `/health` fails if the game thread has stopped, so the probe restarts the replica rather than leaving a page that never starts a game.

```bash
az containerapp show -n find-the-wrecker-api -g $RG -o yaml > app.yaml
```

In `app.yaml`, add under `properties.template`:

```yaml
volumes:
- name: data
  storageName: wreckerdata
  storageType: AzureFile
```

and under the container in `properties.template.containers`:

```yaml
volumeMounts:
- volumeName: data
  mountPath: /data
probes:
- type: Liveness
  httpGet:
    path: /health
    port: 8000
  periodSeconds: 30
```

```bash
az containerapp update -n find-the-wrecker-api -g $RG --yaml app.yaml
```

Then check that `/status` shows `"players": "agents"`, `"persistent": true`, `"live_blocked": null` and at least 11 `recorded_games`, and that `your_address` from a phone on mobile data is the phone's own address. If every visitor showed the same address, the 3-streams limit would apply to all of them together. The page needs the app's address:

```bash
az containerapp show -n find-the-wrecker-api -g $RG --query properties.configuration.ingress.fqdn -o tsv
```

Last, a 25 USD budget on the subscription in Cost Management, with an alert at 100%. It only warns: the guards above are what stop the spending, and it is the one figure that covers the server's ledger and a laptop's together. After that, each new image is rolled out with the `az containerapp update ... --image` line that the workflow's run summary prints.
