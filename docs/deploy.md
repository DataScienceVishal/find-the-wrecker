# Running the server

The server behind [vishalkhan.me/find-the-wrecker](https://vishalkhan.me/find-the-wrecker/) runs on Azure Container Apps, Consumption plan, as `find-the-wrecker-api` in the environment `ai-twin-env` and the resource group `ai-twin-rg`, in France Central. That environment already ran the backend of the [AI Digital Twin](https://github.com/DataScienceVishal/ai-professional-twin), so the commands below start from that app's names.

The server was deployed on 2026-11-22 with the steps under [On Azure Container Apps](#on-azure-container-apps), in the order given. To deploy your own, put your resource group in `RG` and an existing environment's name in `ENV`, change the image and `DEADPAN_ORIGINS` in the create command, and change the `-g` in the roll-out line the workflow prints, which names `ai-twin-rg`.

## Settings

| Variable | Default | What it does |
|---|---|---|
| `DEADPAN_PLAYERS` | `agents` | `scripted` plays free games with no LLM |
| `LIVE_GAMES_ENABLED` | `true` | `false` shows recorded games only |
| `LIVE_GAMES_PER_DAY` | `10` | live LLM games per UTC day |
| `STREAMING_HOURS_PER_DAY` | `3` | hours of streaming per UTC day |
| `STREAMING_MINUTES_PER_ADDRESS` | `30` | minutes of streaming one address may use per UTC day; `0` turns the limit off |
| `DEADPAN_DATA_DIR` | `/data` | the mounted share: ledger, daily counts, cool-down, saved games |
| `DEADPAN_ORIGINS` | the site, and localhost ports 5173 and 5180 | CORS origins, comma-separated, each with its scheme |
| `DEADPAN_COMMIT` | unset | the commit written into each saved game. Unset, the code asks git for the short hash, and writes `unknown` without git; the image sets it from the build argument `GIT_COMMIT`, which the workflow passes as the commit's full SHA |
| `LLM_PROJECT_CEILING_USD` | `4` | the server's lifetime spend ceiling; the deployment sets 20 |
| `LLM_BUDGET_USD` | `30` | the ledger's cap over every project booking into it; the server's ledger holds only this project's calls, so the ceiling above stops first |
| `LLM_SPEND_LEDGER` | `~/.azure-llm-spend.json` | the ledger file that `kickoff --agents`, `batch --agents` and `spend` use; the server ignores it and books into `deadpan-spend.json` on the share |
| `LLM_PRICE_INPUT_PER_M`, `LLM_PRICE_OUTPUT_PER_M` | unset | per-million-token prices; live games need both |
| `LLM_TIMEOUT_SECONDS`, `LLM_MAX_RETRIES` | `300`, `2` | the image sets 60 and 0, so a stalled call ends a game in about a minute |
| `LLM_REASONING_EFFORT` | `low` | sent with every call when `LLM_MODEL` starts with gpt-5, o1, o3 or o4; set it empty for a deployment that rejects the parameter |
| `LLM_TEMPERATURE` | `0.3` | sent only when `LLM_MODEL` does not start with gpt-5, o1, o3 or o4, because gpt-5-mini rejects any temperature but its default |
| `AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_API_KEY` | unset | your Azure resource |
| `AZURE_OPENAI_API_VERSION` | `2024-10-21` | only for an endpoint that does not end in `/openai/v1` |
| `LLM_MODEL` | `gpt-5-mini` | the Azure deployment's name. A name starting with gpt-5, o1, o3 or o4 is treated as a reasoning deployment, so a gpt-5-mini deployment under another name is sent a temperature and gets HTTP 400 |
| `LLM_PROJECT` | `deadpan` | the name the ledger books spend under |
| `PORT` | `8000` | |

A value that does not parse, such as `LIVE_GAMES_PER_DAY=ten`, and a negative or non-finite one, such as `-1` or `nan`, stops the server at start with the variable's name in the error.

Every live game that had at least one call answered is saved on the share, and each one that finished joins the recorded games, so a game paid for once can be shown again for nothing. Games scripted players played are never replayed, so `kickoff --save` and rehearsal output stay out. The share's saved games are checked in a thread after the port opens, so `recorded_games` climbs for a while after a start.

## On a laptop

The README's [Running it on your machine](../README.md#running-it-on-your-machine) starts a local server with scripted players. On the stream that `curl -N` prints from it, each event is an `id:` line, an `event:` line and a `data:` line holding JSON, and the first also carries `retry: 1000`. The kinds are `game`, `tick`, `meeting`, `thinking`, `statement`, `voted`, `result`, `end`, `intermission`, `notice` and `closed`, and a `: ping` line every 15 seconds keeps the connection open.

A stream the server refuses gets one `closed` event with no `id:` line, and a `retry` that keeps a page which never closes its EventSource from asking every second. A full island, or a fourth stream from one address ("This address already has 3 streams open. Close one, then press Watch again."), asks for 5 minutes. A closed day ("Live viewing is closed for today. It opens again at midnight UTC.") or an address that has used its minutes asks for one minute past midnight UTC.

A scripted game shows as `"mode": "live", "played_by": "scripted"`, with empty speech and reasons, and a recorded one as `"mode": "replay"`, with `played_by` taken from its transcript, `gpt-5-mini` for the pilot. A game played through the Flow, live or scripted, also prints its record in the server's log; a replay does not.

`curl http://127.0.0.1:8000/status` shows the players in use, how many recorded games loaded, what is playing, the viewers, the live games and streaming minutes left today, `live_blocked`, which names the guard refusing live LLM games and is null when none does, whether the data is on persistent storage, and `your_address`, the address the stream limits count. With scripted players and `LIVE_GAMES_ENABLED` left on, `live_blocked` is null.

A laptop has no `/data`, so the server's first warning says it is using a temporary folder instead, names it, and says that live LLM games are refused there; the server removes that folder when it stops. To stop a server started in the background without a terminal, signal the uv process alone: a SIGINT sent to its whole process group reaches the server twice, and uvicorn takes the second as a force quit.

## On Azure Container Apps

`.github/workflows/image.yml` runs the tests, then builds the image and publishes it to GHCR, tagged `latest` and with the commit's SHA, on every push to main that changes the code, the map, the recorded games, the tests, the lockfile or the Dockerfile. The image is public there, so the app needs no registry credentials. Both its base images are pinned by digest, and it runs as root; the Dockerfile says what a user of its own would take. The Container App was created once, by hand, following Microsoft's [Use storage mounts in Azure Container Apps](https://learn.microsoft.com/en-us/azure/container-apps/storage-mounts).

Keep this order. The app starts with recorded games only, with no key, no endpoint and no prices, so it can be checked while no paid call is possible, and the key goes in last.

```bash
RG=ai-twin-rg
ENV=$(az containerapp show -n ai-twin-api -g $RG --query properties.managedEnvironmentId -o tsv | xargs basename)
LOCATION=$(az containerapp env show -n $ENV -g $RG --query location -o tsv)
STORAGE=wreckerdata$RANDOM
```

A storage account that accepts TLS 1.2 or later and allows no public blob access, and a classic SMB file share for `/data`:

```bash
az storage account create -g $RG -n $STORAGE -l "$LOCATION" --kind StorageV2 --sku Standard_LRS --min-tls-version TLS1_2 --allow-blob-public-access false
```

```bash
az storage share-rm create -g $RG --storage-account $STORAGE -n wrecker-data --quota 1 --enabled-protocols SMB
```

The app, with recorded games only. `$SHA` is the full SHA of a commit whose image the workflow published, as the Pushed line of a run's summary gives it; the commit's tag rather than `latest` means the revision names the code it runs. The CORS origins are set exactly rather than left to the default, which also allows two localhost ports.

```bash
az containerapp create -n find-the-wrecker-api -g $RG --environment $ENV --image ghcr.io/datasciencevishal/find-the-wrecker-api:$SHA --ingress external --target-port 8000 --min-replicas 0 --max-replicas 1 --cpu 0.25 --memory 0.5Gi --env-vars DEADPAN_PLAYERS=agents LLM_MODEL=gpt-5-mini LLM_PROJECT_CEILING_USD=20 DEADPAN_ORIGINS="https://vishalkhan.me,https://www.vishalkhan.me"
```

With no endpoint or key, `/status` now gives `live_blocked` as "the Azure settings are missing".

One replica at most, because every viewer watches the same game and the limits live in its memory. The smallest size, because one game on the stand-in provider, with the server's modules loaded, peaked at 252 MB on macOS, measured once with `resource.getrusage`. On Azure, Azure Monitor's WorkingSetBytes, as the maximum in each minute, was 327 MB the minute after the replica woke and 347 MB during and after the first public game, against the 0.5 GiB limit. If the logs show the replica restarting, 0.5 vCPU and 1 GiB is the next size up.

The share linked to the environment, with the storage account key. Microsoft recommends a managed identity for new SMB mounts, which takes an identity, a role assignment and an SMB setting on the account; for one small share the key is the shorter path.

```bash
az containerapp env storage set -n $ENV -g $RG --storage-name wreckerdata --storage-type AzureFile --azure-file-account-name $STORAGE --azure-file-account-key "$(az storage account keys list -g $RG -n $STORAGE --query '[0].value' -o tsv)" --azure-file-share-name wrecker-data --access-mode ReadWrite
```

The share is mounted at `/data`, a liveness probe on `/health` is added, and the replica gets time to finish a call before it is killed, all through the app's YAML: export it, edit it, and update. `app.yaml` is in `.gitignore` and `.dockerignore`, because it holds the subscription's ids, and the endpoint once that is set.

```bash
az containerapp show -n find-the-wrecker-api -g $RG -o yaml > app.yaml
```

In `app.yaml`, add under `properties.template`:

```yaml
terminationGracePeriodSeconds: 75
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

`/health` fails if the game thread has stopped, so the probe restarts the replica rather than leaving a page that never starts a game.

The 75 seconds are for stopping: Container Apps sends SIGTERM and kills the replica 30 seconds later unless the template says otherwise. If a live game has a call to Azure in flight then, the server waits up to `LLM_TIMEOUT_SECONDS` plus 5 seconds, 65 with the image's settings, for the reply to come back and be booked in the spend ledger, and ends the game before its next turn.

75 covers that wait and the second or so uvicorn takes to close the streams first, so raising `LLM_TIMEOUT_SECONDS` means raising this too. No call goes to Azure once stopping has begun, a re-ask after a rejected reply included, so the wait is for one call at most.

With the share mounted, a new share needs a spend ledger. Without one the server keeps live games off, recorded games go on, `/status` answers 200, and its `live_blocked` says to run `serve --create-ledger` once. That writes an empty `deadpan-spend.json` into `DEADPAN_DATA_DIR` and exits, and it refuses if a ledger is already there, if a `.part` file sits beside it, or if the folder does not exist. On the app it would be the line below. It has not been run, and the live share does not need it, because its ledger already exists.

```bash
az containerapp exec -n find-the-wrecker-api -g $RG --command "serve --create-ledger"
```

The ledger, `live-today.json` and `live-cool-down.json` are each written to a `.part` beside the file and renamed over it, so a failed rename can leave `.part` files on the share. A ledger's `.part` holds its last write: restore the ledger from it rather than writing a new one.

Last, the key, the endpoint and both prices. From the repository's root, with `.env` filled in, load it into the shell:

```bash
set -a; . ./.env; set +a
```

```bash
az containerapp secret set -n find-the-wrecker-api -g $RG --secrets azure-key="$AZURE_OPENAI_API_KEY"
```

```bash
az containerapp update -n find-the-wrecker-api -g $RG --set-env-vars AZURE_OPENAI_ENDPOINT="$AZURE_OPENAI_ENDPOINT" AZURE_OPENAI_API_KEY=secretref:azure-key LLM_PRICE_INPUT_PER_M="$LLM_PRICE_INPUT_PER_M" LLM_PRICE_OUTPUT_PER_M="$LLM_PRICE_OUTPUT_PER_M"
```

Check that all four are set in the shell first. An endpoint or key that reaches the app empty is logged when it starts, empty prices show only in `/status`, and either way the app refuses live games.

On revision `find-the-wrecker-api--0000002`, after these steps, `/status` gave `"players": "agents"`, `"persistent": true`, `"live_blocked": null`, 11 `recorded_games`, 10 live games and 180 streaming minutes left. CORS sent `access-control-allow-origin` for `https://vishalkhan.me` and nothing for another origin, `/live` answered 200 with `text/event-stream`, and `/health` answered 200. When checking `/live` by hand, hang up within 10 seconds, with curl's `--max-time 5` for instance: a stream held longer can start a live game, which is paid for. The page reads the address from `DEADPAN_API` in `src/deadpan/config.ts` in the site's repository:

```bash
az containerapp show -n find-the-wrecker-api -g $RG --query properties.configuration.ingress.fqdn -o tsv
```

`your_address` in `/status` is the address the stream limits count. On 2026-11-22 the first request after the replica scaled up from zero showed 100.100.1.42, an internal address of the activator in front of the app, which it appends after the visitor's, and later requests showed the caller's public address; that was seen from one Mac. The code now passes over one trailing entry in 100.64.0.0/10, never more than one, so a cold start shows the visitor too. A phone on mobile data has not been tried.

`az containerapp logs show -n find-the-wrecker-api -g $RG --tail 30` shows the server's log. A ledger problem is logged once when it begins and once when it ends, and a missing endpoint or key is logged at start with the hint that `DEADPAN_PLAYERS=scripted` needs no Azure. Each new image is rolled out with the `az containerapp update ... --image` line that the workflow's run summary prints.

## Streams longer than 240 seconds

Container Apps' HTTP ingress ends every request at 240 seconds: [Ingress in Azure Container Apps](https://learn.microsoft.com/en-us/azure/container-apps/ingress-overview) gives "Request time out is 240 seconds", with no setting for it. A game that runs longer has its stream cut part way. The page's EventSource then reconnects after the 1,000 ms the stream's first event asked for, sending the last id it got as `Last-Event-ID`, and the server sends only the events after that one; `tests/test_server.py` checks the resume. A reconnect that missed `end` gets the rest of the game and `end`, and no new game starts for it.

Nobody has seen that happen on Azure yet. The first public game, at about 23:46 UTC on 2026-11-22, took 76 seconds, timed from the page's stream in headless Chrome, and ended at its first meeting, with the wrecker sent ashore. Its transcript is on the share, not in this repository.

## Limits on watching

Nothing connects until a reader presses Watch, and the page asks for one game a press. It closes its stream after `end`, so a tab left open does not keep the replica awake, and also as soon as its tab is hidden, saying "Stopped watching while this tab was in the background."; the reader then presses Watch again. A live game with LLM players starts only once someone has watched for 10 seconds without a break, so a visit of a moment takes none of the day's 10, while replays and scripted games start at once.

A live game that no stream has watched for 60 seconds ends at its next step, and the part already paid for is saved on the share. A reader who comes back to the tab within that minute and presses Watch gets the same game, caught up from its start.

After 3 hours of streaming in a UTC day, the server stops streaming anything, recorded games included, until midnight UTC, and it allows at most 3 open streams from one address and 200 in all. An address that has watched for 30 minutes in a UTC day is refused until midnight UTC with "This address has watched for 30 minutes today, the most one address may. It can watch again from midnight UTC." That count is kept in memory, so a restart hands it back, and it counts raw addresses, so a client whose IPv6 address rotates gets past it.

Past a closed day or a used-up address, a reconnect is let in only if the server saw that address watching the game in play when the limit hit, one stream at a time, and that stream ends with the game.

## What it costs

At the size above, 0.25 vCPU and 0.5 GiB, and consumption list rates of 0.000024 USD a vCPU-second and 0.000003 USD a GiB-second, 3 hours awake a day for 31 days comes to about 2.5 USD a month. That is before the monthly free grant of 180,000 vCPU-seconds and 360,000 GiB-seconds. Over 31 days the server alone would use 83,700 vCPU-seconds and 167,400 GiB-seconds, under half of it, so whether the bill is above zero depends on how much of the grant the twin's app already uses.

At the next size up, 0.5 vCPU and 1 GiB, the same hours come to about 5 USD. Check both rates against the Azure pricing page before relying on either figure.

The streaming cap does not bound this. Container Apps keeps a replica awake until 300 seconds pass with no request, so a script that asks for `/health` every 4 minutes keeps it up all day, about 20 USD a month at these rates, and nothing in the code can stop Azure billing a request. The server writes no access log, so a long URL does not become a long log line, and Container Apps' ingress HTTP logs, which are off by default, should stay off for the same reason.

Two settings would limit how long that goes unnoticed and what logging adds to it, and neither is in place yet. The first is a budget on the app's own resources, the Container App and its storage account, rather than on `ai-twin-rg`, which also holds the twin's app: about 5 USD a month, twice the expected 2.5, with an actual and a forecast alert, since cost data arrives hours late.

In the portal's budget form the filter for this is ResourceId, as there is no plain Resource filter, and a resource created that day is not listed until its cost data catches up, 8 to 24 hours later.

The second is a daily cap of 0.2 GB on the Log Analytics workspace the environment writes to, which the twin's app shares: far above the near-zero volume the workspace billed in the 30 days to 2026-11-22, so it only bites if something floods the logs.

A monthly budget on the whole subscription in Cost Management, set below what the subscription's credit can absorb, with an alert at 100%, would only warn, since the guards in the README are what stop the spending on calls, but it is the one figure that covers the server's ledger and a laptop's together. Every budget amount is in the subscription's billing currency, so a USD figure has to be converted first.
