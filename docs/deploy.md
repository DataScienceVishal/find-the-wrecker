# Running the server on Azure Container Apps

These are the settings and the steps for deploying the server behind a page on vishalkhan.me. It is not deployed yet. None of the `az` steps below has been run: they were checked against the code and Microsoft's page, not against Azure, and only the anonymous image pull has been tried. They put the app in the resource group and Container Apps environment that already run the backend of the [AI Digital Twin](https://github.com/DataScienceVishal/ai-professional-twin), so the commands start from that app's names. To deploy your own, put your resource group in `RG` and an existing environment's name in `ENV`, change the image and `DEADPAN_ORIGINS` in the create command, and change the `-g` in the roll-out line the workflow prints, which names `ai-twin-rg`.

## Settings

| Variable | Default | What it does |
|---|---|---|
| `DEADPAN_PLAYERS` | `agents` | `scripted` plays free games with no LLM |
| `LIVE_GAMES_ENABLED` | `true` | `false` shows recorded games only |
| `LIVE_GAMES_PER_DAY` | `10` | live LLM games per UTC day |
| `STREAMING_HOURS_PER_DAY` | `3` | hours of streaming per UTC day |
| `DEADPAN_DATA_DIR` | `/data` | the mounted share: ledger, daily counts, saved games |
| `DEADPAN_ORIGINS` | the site, and localhost ports 5173 and 5180 | CORS origins, comma-separated, each with its scheme |
| `LLM_PROJECT_CEILING_USD` | `4` | the server's lifetime spend ceiling; the deploy command sets 20 |
| `LLM_BUDGET_USD` | `30` | the ledger's cap over every project booking into it; the server's ledger holds only this project's calls, so the ceiling above stops first |
| `LLM_PRICE_INPUT_PER_M`, `LLM_PRICE_OUTPUT_PER_M` | unset | per-million-token prices; live games need both |
| `LLM_TIMEOUT_SECONDS`, `LLM_MAX_RETRIES` | `300`, `2` | the image sets 60 and 0, so a stalled call ends a game in about a minute |
| `LLM_REASONING_EFFORT` | `low` | sent with every call when `LLM_MODEL` starts with gpt-5, o1, o3 or o4; set it empty for a deployment that rejects the parameter |
| `AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_API_KEY` | unset | your Azure resource |
| `AZURE_OPENAI_API_VERSION` | `2024-10-21` | only for an endpoint that does not end in `/openai/v1` |
| `LLM_MODEL` | `gpt-5-mini` | the Azure deployment's name. A name starting with gpt-5, o1, o3 or o4 is treated as a reasoning deployment, so a gpt-5-mini deployment under another name is sent a temperature and gets HTTP 400 |
| `LLM_PROJECT` | `deadpan` | the name the ledger books spend under |
| `PORT` | `8000` | |

A value that does not parse, such as `LIVE_GAMES_PER_DAY=ten`, and a negative or non-finite one, such as `-1` or `nan`, stops the server at start with the variable's name in the error.

Every live game that had at least one call answered is saved on the share, and each one that finished joins the recorded games, so a game paid for once can be shown again for nothing.

## Deploying it

`.github/workflows/image.yml` runs the tests and then builds the image and publishes it to GHCR, on every push to main that changes the code, the map, the recorded games, the tests, the lockfile or the Dockerfile. The image is public there (an anonymous pull of its manifest works), so the app needs no registry credentials. The Container App is created once, by hand, and the commands follow Microsoft's [Use storage mounts in Azure Container Apps](https://learn.microsoft.com/en-us/azure/container-apps/storage-mounts) page.

The create command reads the endpoint, the key and both prices from your shell. If they live in `.env`, load them first with `set -a; . ./.env; set +a`. One that is unset goes in empty, with no error. A missing endpoint or key is logged when the app starts, missing prices show only in the `/status` check at the end, and either way the app refuses live games.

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

The app itself, with the CORS origins set exactly rather than left to the default, which also allows two localhost ports:

```bash
az containerapp create -n find-the-wrecker-api -g $RG --environment $ENV --image ghcr.io/datasciencevishal/find-the-wrecker-api:latest --ingress external --target-port 8000 --min-replicas 0 --max-replicas 1 --cpu 0.25 --memory 0.5Gi --secrets azure-key="$AZURE_OPENAI_API_KEY" --env-vars DEADPAN_PLAYERS=agents AZURE_OPENAI_API_KEY=secretref:azure-key AZURE_OPENAI_ENDPOINT="$AZURE_OPENAI_ENDPOINT" LLM_MODEL=gpt-5-mini LLM_PRICE_INPUT_PER_M="$LLM_PRICE_INPUT_PER_M" LLM_PRICE_OUTPUT_PER_M="$LLM_PRICE_OUTPUT_PER_M" LLM_PROJECT_CEILING_USD=20 DEADPAN_ORIGINS="https://vishalkhan.me,https://www.vishalkhan.me"
```

One replica at most, because every viewer watches the same game and the limits live in its memory. The smallest size, because one game on the stand-in provider, with the server's modules loaded, peaked at 252 MB on macOS; that was measured once, by a throwaway script reading `resource.getrusage` (whose `ru_maxrss` is in bytes on macOS and kilobytes on Linux). Linux may use more, and if the logs show the replica restarting, 0.5 vCPU and 1 GiB is the next size up.

The share is mounted at `/data`, a liveness probe on `/health` is added, and the replica gets time to finish a call before it is killed, all through the app's YAML: export it, edit it, and update. `app.yaml` is in `.gitignore` and `.dockerignore`, because it holds the endpoint and the subscription's ids.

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

`/health` fails if the game thread has stopped, so the probe restarts the replica rather than leaving a page that never starts a game. The 75 seconds are for stopping: Container Apps sends SIGTERM and kills the replica 30 seconds later unless the template says otherwise. If a live game has a call to Azure in flight then, the server waits up to `LLM_TIMEOUT_SECONDS` plus 5 seconds, 65 with the image's settings, for the reply to come back and be booked in the spend ledger, and ends the game before its next turn. 75 covers that wait and the second or so uvicorn takes to close the streams first, so raising `LLM_TIMEOUT_SECONDS` means raising this too. A re-ask after a rejected reply can start a second call inside that wait, which the 75 seconds do not cover.

Then check that `/status` shows `"players": "agents"`, `"persistent": true`, `"live_blocked": null` and at least 11 `recorded_games`, and that `your_address` from a phone on mobile data is the phone's own address. If every visitor showed the same address, the 3-streams limit would apply to all of them together. The page needs the app's address:

```bash
az containerapp show -n find-the-wrecker-api -g $RG --query properties.configuration.ingress.fqdn -o tsv
```

After that, each new image is rolled out with the `az containerapp update ... --image` line that the workflow's run summary prints.

## What it costs

At the size above, 0.25 vCPU and 0.5 GiB, and consumption list rates of 0.000024 USD a vCPU-second and 0.000003 USD a GiB-second, 3 hours awake a day for 31 days comes to about 2.5 USD a month. That is before the monthly free grant of 180,000 vCPU-seconds and 360,000 GiB-seconds. Over 31 days the server alone would use 83,700 vCPU-seconds and 167,400 GiB-seconds, under half of it, so whether the bill is above zero depends on how much of the grant the twin's app already uses. At the next size up, 0.5 vCPU and 1 GiB, the same hours come to about 5 USD, the figure the README gave before. Check both rates against the Azure pricing page before relying on either figure.

The streaming cap does not bound this. Container Apps keeps a replica awake until 300 seconds pass with no request, so a script that asks for `/health` every 4 minutes keeps it up all day, about 20 USD a month at these rates, and nothing in the code can stop Azure billing a request. Two settings limit how long that goes unnoticed and what logging adds to it: a budget on the resource group, for example 5 USD a month, twice the expected 2.5, with an actual and a forecast alert, since cost data arrives hours late; and a daily cap of 0.2 GB on the Log Analytics workspace the environment writes to, which the twin's app shares. The server writes no access log, so a long URL does not become a long log line, and Container Apps' ingress HTTP logs, which are off by default, should stay off for the same reason.

Last, a 25 USD budget on the subscription in Cost Management, with an alert at 100%. It only warns: the guards in the README are what stop the spending on calls, and it is the one figure that covers the server's ledger and a laptop's together.
