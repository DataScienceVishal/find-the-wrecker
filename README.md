# Find the Wrecker

A hidden-role game in the same genre as Among Us and Werewolf, with its own island setting and rules, played by LLM agents on a CrewAI Flow. Six players keep a lighthouse island running, and one of them, the wrecker, is secretly taking the others out. In each meeting every player says where they were and whom they saw, and then everyone votes on whom to send ashore. The game is built to measure one thing: whether LLM players use evidence they hold. A keeper who stood in the Kitchen at tick 3 can tell that a claim of being alone in the Kitchen at tick 3 is false.

Deadpan was the working title, and it is still the Python package's name. Status on 2026-11-22: the engine, the LLM players, the claim checker, the offline re-votes and the live server are built, and an 11-game pilot has been played. The 60-game batch has not been run yet, so this README covers the pilot and the server, and the full write-up comes with the batch.

## The pilot

The pilot is 11 games, seeds 1 to 11, played on 2026-11-21 with gpt-5-mini speaking and voting for every seat. It cost 0.123 USD in all, the sum of the spend each transcript records. The transcripts are in `transcripts/pilot/`, and every figure below comes from two commands that read them and call nothing:

```bash
uv run truth transcripts/pilot/*.json
```

```bash
uv run evaluate transcripts/pilot/*.json
```

Every claim a player makes in a meeting, of the form "at tick 3 I was in the Yard and saw Cleo", is checked against what that player really saw. The keepers made 126 claims: 117 true, 8 that left someone out, and 1 that named a body among the people seen. The wrecker made 35: 23 true, 7 that left someone out, 3 in the wrong room and 2 naming someone who was not there.

In 8 of the 13 meetings, some keeper's own sightings disproved a claim the wrecker made, and 8 of the 12 keepers who held such a disproof then voted for the wrecker.

`evaluate` re-votes the 12 meetings whose turns were recorded. Each keeper's recorded view goes to a different voter, while the wrecker's vote stays as it was:

| Voters | Wrecker sent ashore | A keeper sent ashore |
|---|---|---|
| The LLM players, as recorded | 7 of 12 | 3 of 12 |
| A rule-based detective | 2 of 12 | 1 of 12 |
| Random voters, mean of 1,000 draws | 1.3 of 12 | 5.4 of 12 |

The detective votes only on evidence it holds and skips otherwise, so it seldom sends anyone ashore. Where a keeper held a disproof, though, it voted for the wrecker 11 times out of 12, against 8 for the LLM players. Eleven games is a pilot. None of these differences is significant (McNemar p = 0.25 on the meetings where only one set of voters caught the wrecker), and they are here to show what the checker measures, not as a result.

## Watching a game live

`src/deadpan/server/` plays one game at a time and streams it over Server-Sent Events to everyone watching, for the page at vishalkhan.me/find-the-wrecker/. A game is live, with gpt-5-mini speaking and voting through the same CrewAI Flow, when every guard allows it. Otherwise it is a recorded game, played again through the engine from its recorded replies, which reproduces each of the 11 pilot games exactly. The stream says which kind it is and who played.

The guards, in the order they are checked:

1. `LIVE_GAMES_ENABLED`. False means recorded games only.
2. 10 live games a UTC day.
3. The Azure settings, both token prices, and the spend ledger on the mounted share. Without the prices the ledger counts tokens but cannot stop at a dollar figure, and without the share its counts reset on every restart. If any is missing the server shows recorded games, and `/status` says which is missing.
4. The server's own spend ledger, which stops live games at 20 USD in total, ever.

Two more limits are on watching rather than playing. After 3 hours of streaming in a UTC day, the page is told that live viewing is closed until midnight UTC, so the app can scale to zero. And there can be at most 3 open streams from one address and 200 in all. A forgotten tab cannot keep the server awake either, because the page streams one game per press of its Watch button.

### Running it on your machine

```bash
DEADPAN_PLAYERS=scripted uv run serve
```

This plays free games with scripted players at http://127.0.0.1:8000. In a second terminal, this prints the events as they arrive:

```bash
curl -N http://127.0.0.1:8000/live
```

`curl http://127.0.0.1:8000/status` shows what is playing and why live games are or are not allowed. On a laptop there is no `/data`, and the first log line says the server is using a temporary folder instead, which is also why it refuses live LLM games there.

### Settings

| Variable | Default | What it does |
|---|---|---|
| `DEADPAN_PLAYERS` | `agents` | `scripted` plays free games with no LLM |
| `LIVE_GAMES_ENABLED` | `true` | `false` shows recorded games only |
| `LIVE_GAMES_PER_DAY` | `10` | live LLM games per UTC day |
| `STREAMING_HOURS_PER_DAY` | `3` | hours of streaming per UTC day |
| `DEADPAN_DATA_DIR` | `/data` | the mounted share: ledger, daily counts, saved games |
| `DEADPAN_ORIGINS` | the site, and localhost ports 5173 and 5180 | CORS origins, comma-separated |
| `LLM_PROJECT_CEILING_USD` | `4` | the server sets 20, its lifetime spend ceiling |
| `LLM_PRICE_INPUT_PER_M`, `LLM_PRICE_OUTPUT_PER_M` | unset | per-million-token prices; live games need both |
| `LLM_TIMEOUT_SECONDS`, `LLM_MAX_RETRIES` | `300`, `2` | the server sets 60 and 1, so a stalled call ends a game in about two minutes |
| `AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_API_KEY`, `LLM_MODEL` | | as for the command line |
| `PORT` | `8000` | |

Every live game's transcript is saved to the share and added to the recorded games, so a game that was paid for once can be shown again for nothing.

### Deploying it

`.github/workflows/image.yml` runs the tests and then builds the image, on every push to main that touches the server, and publishes it to GHCR. The Container App is created once, by hand, in the twin's resource group and environment. The commands below follow Microsoft's "Use storage mounts in Azure Container Apps" page, and every value comes from the shell.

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
az containerapp create -n find-the-wrecker-api -g $RG --environment $ENV --image ghcr.io/datasciencevishal/find-the-wrecker-api:latest --ingress external --target-port 8000 --min-replicas 0 --max-replicas 1 --cpu 0.25 --memory 0.5Gi --secrets azure-key="$AZURE_OPENAI_API_KEY" --env-vars AZURE_OPENAI_API_KEY=secretref:azure-key AZURE_OPENAI_ENDPOINT="$AZURE_OPENAI_ENDPOINT" LLM_MODEL=gpt-5-mini LLM_PRICE_INPUT_PER_M="$LLM_PRICE_INPUT_PER_M" LLM_PRICE_OUTPUT_PER_M="$LLM_PRICE_OUTPUT_PER_M" LLM_PROJECT_CEILING_USD=20 LLM_TIMEOUT_SECONDS=60 LLM_MAX_RETRIES=1
```

One replica at most, because every viewer watches the same game, and the smallest size because one game on the stand-in provider, with the server's modules loaded, peaked at 252 MB on macOS (`resource.getrusage`). Linux may use more, and if the logs show the replica restarting, 0.5 vCPU and 1 GiB is the next size up.

The share is mounted at `/data` through the app's YAML: export it, add the volume, and update.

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
```

```bash
az containerapp update -n find-the-wrecker-api -g $RG --yaml app.yaml
```

Then check that `/status` shows `"persistent": true` and `"live_blocked": null`, and that `your_address` from a phone on mobile data is the phone's own address. If every visitor showed the same address, the 3-streams limit would apply to all of them together. The page needs the app's address:

```bash
az containerapp show -n find-the-wrecker-api -g $RG --query properties.configuration.ingress.fqdn -o tsv
```

Last, a 25 USD budget on the subscription in Cost Management, with an alert at 100%. It only warns: the guards above are what stop the spending. After that, each new image is rolled out with the `az containerapp update ... --image` line that the workflow's run summary prints.
