# Find the Wrecker

[![Tests and server image](https://github.com/DataScienceVishal/find-the-wrecker/actions/workflows/image.yml/badge.svg?branch=main)](https://github.com/DataScienceVishal/find-the-wrecker/actions/workflows/image.yml)

Find the Wrecker measures whether LLM players act on evidence they hold. It is a hidden-role game in the same genre as Among Us and Werewolf, with its own island setting and rules: six players keep a lighthouse running overnight, and one of them, the wrecker, is secretly taking the others out. In each meeting every player makes structured claims about where they were and whom they saw, and then everyone votes on whom to send ashore. A keeper who stood in the Kitchen at tick 3 can tell that a claim of being alone in the Kitchen at tick 3 is false, so the game can count each time a keeper held a disproof of a wrecker claim and see whether that keeper then voted for the wrecker.

The LLM players only talk and vote. Scripted code moves every player, does the jobs and makes the wrecker's strikes, so every call to gpt-5-mini is a meeting turn, made through a CrewAI Flow.

In the 12 pilot meetings that can be re-voted, from 10 of the 11 games, keepers who held a disproof voted for the wrecker 6 times in 9. Set against the other keepers in the same meetings, who did so 2 times in 9, that looks like evidence being used; set against keepers in meetings where nobody held a disproof, who did so 19 times in 26, it does not. With 9 holders in all, and votes in one meeting that are not independent, the pilot cannot say whether holding the evidence changes the vote. A 60-game batch is planned and has not been run. The figures, and a checker bug an audit found in them, are under [The pilot](#the-pilot). The Python package is still called `deadpan`, the working title.

## The pilot

The pilot is 11 games, seeds 1 to 11, played on 2026-11-21 with gpt-5-mini speaking and voting for every seat. It cost 0.123 USD in all, the sum of the spend each transcript records; with jq installed, `jq -s 'map(.spend.usd) | add' transcripts/pilot/*.json` prints 0.123018. The games span two versions of the speak prompt. Seed 7, the first live game, was played at commit 5de384c, and the other ten at fcfc8e8, after 284cf6c had added the line "a body is not someone you saw". Keepers won 10 of the 11 games, 7 by sending the wrecker ashore and 3 by finishing the jobs, and the wrecker won seed 9 by parity; `jq -r '"\(.state.winner) by \(.state.reason)"' transcripts/pilot/*.json | sort | uniq -c` counts them.

The figures below come from two commands that read `transcripts/pilot/` and call nothing, and the votes quoted for seeds 7 and 10 from `uv run replay` on those games:

```bash
uv run truth transcripts/pilot/*.json
```

```bash
uv run evaluate transcripts/pilot/*.json
```

Each claim, of the form "at tick 3 I was in the Yard and saw Cleo", is checked against the trail of where every player really was. Only these structured claims are checked, never the free-text speech that goes with them. The keepers made 126 claims: 125 true and 1 that named a body among the people seen, which is not counted as a lie because the body was there; that one is seed 7's, from before the prompt change. The wrecker made 35: 29 true, 3 in the wrong room, 2 naming someone who was not there, and 1 that left out a player still in the game.

These are not the figures this README first published. An eval audit found that the checker counted leaving out a player who had already been taken out as an omission, and as a disproof, while the speak prompt tells players to list only players still in the game. Players were marked down for doing what the prompt said: all 8 keeper omissions and 6 of the wrecker's 7 were this. Since commit 814ea9a a player who is out by the meeting may be listed or left out, and the meetings with a disproof fell from 8 to 5, and disproof holders voting for the wrecker from 8 of 12 to 6 of 9 (`uv run truth` at 814ea9a^ prints the old figures).

In 5 of the 13 meetings, some keeper's own sightings disproved a claim the wrecker made. Counting a keeper once per meeting, keepers held such a disproof 9 times and voted for the wrecker in 6 of them. In the 12 meetings `evaluate` re-votes (seed 7's cannot be, as below), keepers holding no disproof voted for the wrecker 21 times in 35: 2 times in 9 beside a holder in one of those 5 meetings, and 19 times in 26 in the 7 where nobody held one. In seed 10 the wrecker, Esme, left Finn out of a claim, and Bram's and Finn's own sightings disproved it. Neither voted for her: Finn named Bram as his suspect and voted for him, Bram tried to vote for himself and then voted for Dev, and Bram was sent ashore.

`evaluate` re-votes 12 of the 13 meetings; seed 7 was saved before transcripts kept the turns. Each keeper's recorded view goes to a different voter, the wrecker's vote stays as it was, and the votes are counted by the game's own rule: the player with the most votes goes ashore, unless skip has the most, or the most is shared, with skip or with another player.

| Voters in the keepers' seats | Wrecker sent ashore, all 12 | in the 5 with a disproof | in the 7 without | A keeper sent ashore, all 12 |
|---|---|---|---|---|
| The LLM players, as recorded | 7 | 2 | 5 | 3 |
| A rule-based detective | 2 | 1 | 1 | 0 |
| Random voters, exact expectation | 1.3 | 0.5 | 0.8 | 5.3 |
| Every keeper skips | 0 | 0 | 0 | 0 |

The LLM tables sent the wrecker ashore more often in meetings where nobody held a disproof (5 of 7) than where someone did (2 of 5), so most of the time they found the wrecker through something this measure does not count.

The detective scores claims with the same rule that decides who holds a disproof. A disproved claim gives the wrecker 2 points and no keeper's claim was disproved, so in those 9 seats nothing tied the wrecker and it voted for the wrecker every time: it is a ceiling for using the evidence, not a rival player. In seats with no disproof it can still vote for a player it saw strike, or for the one player last seen with the victim in the body's room, and it skips otherwise. The last-seen rule gave it four votes for the wrecker in such seats and sent the wrecker ashore in seed 5's second meeting, its 1 of 7 where nobody held a disproof. Everywhere else it skipped, which is why its table sends so few ashore. Only one meeting with a disproof split the LLM and detective tables on whether the wrecker went ashore, so no test can separate them (an exact McNemar test gives p = 1.0). With 12 meetings from 10 games, these are counts to plan the batch with.

Seed 7 shows where the measure stops. The wrecker, Cleo, made three claims that were all true, and used her speech to call Bram's account suspicious, reading his listing of Ada's body under "saw" as a claim that Ada was alive, which is the reading the prompt line from 284cf6c is there to stop. Four of the five votes sent Bram, who had found the body, ashore.

## Related work

QUACK ([Yuan et al., EMNLP 2026](https://aclanthology.org/2026.emnlp-main.687/)) got there first on checking what players say against what they really did, in a game close to this one: six players, one impostor and a 10-room map, where GPT-5.5 pulls claims out of the free-text discussion and plain code checks each one against the speaker's logged trajectory. QUACK's players are vision-language models; here the whole game is text, and the checker covers the location and sighting part of QUACK's check, with claims written in a fixed structure so that no model has to read them. Whether voters act on evidence they hold has been measured before as well: [Hoodwinked](https://arxiv.org/abs/2308.01404) compared how eyewitnesses of a murder and players who saw nothing voted, [SocialGrid](https://arxiv.org/abs/2604.16022) compared crewmates' votes with chance in a game with no discussion, and Werewolf players in [Gao et al.](https://arxiv.org/abs/2607.10814), shown a hand-weighted belief state, followed its top suspect in about 21% of their actions. The question here is narrower, whether a keeper votes for the wrecker when the keeper's own recorded sightings disprove one of the wrecker's claims, and the yardsticks are those same recorded views voted again offline by a rule-based detective and by random voters. [Golechha and Garriga-Alonso](https://arxiv.org/abs/2504.04072) separate lying from deception without lying, and this checker catches only the first.

## Before you start

You need [uv](https://docs.astral.sh/uv/). Run every command from the repository's root folder, because the map and the recorded games are found by paths relative to it. The first command downloads Python 3.12 if you do not have it, and CrewAI's dependencies: about 1.5 GB on disk in all, measured on a clean machine with uv's download cache included (the `.venv` itself is about 780 MB), so it takes a few minutes.

## Tests

```bash
uv run pytest
```

The suite makes no call to Azure or anywhere else. pytest-socket blocks network sockets for the whole run (`addopts` in `pyproject.toml`), and the stand-in provider in `tests/stand_in.py` answers wherever Azure would, with whatever each test gives it: replies in a fixed order, a legal skip or empty statement for any meeting prompt, or an error such as Azure's 404. `tests/test_boundaries.py` fails if any module but `src/deadpan/llm/adapter.py` imports the OpenAI SDK, and `tests/golden/` holds the full output of `truth` and `evaluate` on the pilot, so a change to any pilot figure fails `tests/test_golden.py` until the golden files are written again with the two commands in its comment, and the commit says why. The workflow behind the badge runs the same suite before it builds the server's image.

## Playing a game in the terminal

`uv run kickoff --seed 7` plays one game with scripted players, for nothing, and prints its record. With `--agents`, gpt-5-mini speaks and votes for every seat, which costs money and needs the Azure settings: copy `.env.example` to `.env`, fill it in, and run `uv run --env-file .env kickoff --seed 12 --agents`. That game is saved under `transcripts/`. Three more commands call nothing: `uv run replay <transcript> --turns` prints a saved game with every prompt and reply, `uv run --env-file .env check-azure` shows where calls would go without making one, and `uv run spend` shows the calls and tokens booked in the shared ledger at `~/.azure-llm-spend.json`, and their cost when run with `--env-file .env`, which holds the prices.

## Watching a game live

`src/deadpan/server/` plays one game at a time and streams it over Server-Sent Events to everyone watching, for a page on vishalkhan.me that is not live yet and whose code is not published. A game is live, with gpt-5-mini speaking and voting through the same CrewAI Flow, when every guard below allows it. Otherwise it is a recorded game, played again through the engine from its recorded replies; `tests/test_recorded.py` checks that each of the 11 pilot games comes out the same, apart from the log of rejected replies (2 of them, both in seed 10). The stream says whether its game is live or recorded, and who played it.

The guards on live games with LLM players, in the order `Programme.blocked()` in `src/deadpan/server/games.py` checks them:

1. `LIVE_GAMES_ENABLED`. False means recorded games only.
2. The Azure settings, both token prices, and the share mounted at `/data`. Without both prices the ledger cannot stop at a dollar figure, so this guard refuses, and without the share the counts below would reset on every restart.
3. 10 live games a UTC day. A game that fails part way still counts.
4. The server's own spend ledger, a file on the share, which stops live games once they have cost `LLM_PROJECT_CEILING_USD` in total: 4 USD by default, and 20 USD with the deploy command in [docs/deploy.md](docs/deploy.md). The 20 belongs to that share, so a new share starts a new 20, and the 30 USD cap that a laptop's ledger keeps for all projects cannot see it. The same guard refuses when the ledger on the share cannot be read, and, until the server restarts, once the ledger has failed to book a call.
5. A 15-minute wait after a live game stops on a failed call to Azure. The failed game has used one of the day's 10, so without the wait a broken endpoint would use up the day in a few minutes, calling Azure each time. A game stopped at the spend ceiling starts no wait, because guard 4 then refuses.

When a guard refuses, the server shows recorded games, and `/status` names the first guard that refused. Scripted players skip guards 2 to 5, because their games cost nothing; `LIVE_GAMES_ENABLED=false` still stops them, and recorded games play instead.

A live game with LLM players starts only once someone has been watching for 10 seconds without a break, so a visit of a moment takes none of the day's 10; replays and scripted games start at once. A live game that no stream has watched for 60 seconds ends at its next step, and the part already paid for is saved on the share. The minute is there because the page closes its stream while its tab is hidden, so looking at another tab for less than that does not lose the game.

Two more limits apply to watching. After 3 hours of streaming in a UTC day, the server stops streaming anything, recorded games included, until midnight UTC, and there can be at most 3 open streams from one address and 200 in all. The page closes its stream when a game ends, so a tab left open does not keep the server awake, but a client that holds a stream open can use up the day's 3 hours by itself: nothing yet shares them out by address. The 3 hours also do not bound the bill, because any request, `/health` included, keeps the replica awake; [docs/deploy.md](docs/deploy.md) has the cost figures and the alerts that watch them.

### Running it on your machine

```bash
DEADPAN_PLAYERS=scripted uv run serve
```

This plays free games with scripted players at http://127.0.0.1:8000. Wait for the line `Uvicorn running on http://127.0.0.1:8000`. In a second terminal, this prints the events as they arrive, until you stop it with Ctrl-C:

```bash
curl -N http://127.0.0.1:8000/live
```

Each event comes as an `id:` line, an `event:` line and a `data:` line holding JSON, and the first event also carries `retry: 1000`. The kinds are `game`, `tick`, `meeting`, `thinking`, `statement`, `voted`, `result`, `end`, `intermission`, `notice` and `closed`, and a `: ping` line every 15 seconds keeps the connection open. The first event, `game`, names the wrecker: viewers see everything, which is what lets the page mark a false claim as it is spoken. A scripted game shows as `"mode": "live", "played_by": "scripted"`, a recorded one as `"mode": "replay"` with `played_by` naming the model, and scripted players leave their speech and reasons empty. When a game ends, the server also prints a plain-text record of it in its own terminal.

`curl http://127.0.0.1:8000/status` shows the players in use, what is playing, how many recorded games loaded, and why live LLM games are or are not allowed. With scripted players, and `LIVE_GAMES_ENABLED` left on, `live_blocked` is null. A laptop has no `/data`, so the server's first warning says it is using a temporary folder instead, names it, and says that live LLM games are refused there; the server removes that folder when it stops. To stop a server started in the background without a terminal, signal the uv process alone: a SIGINT sent to its whole process group reaches the server twice, and uvicorn takes the second as a force quit.

The settings, the steps for deploying to Azure Container Apps and what the deployment costs are in [docs/deploy.md](docs/deploy.md).

## What it does not do

It does not let the LLM plan. Movement, jobs and strikes are scripted, so nothing here says whether gpt-5-mini could play the whole game. It checks only the structured claims, never the speech, so a wrecker who misleads with true claims, as in seed 7, passes. It has one model and 11 games; a 60-game batch on seeds 101 to 160 is planned and has not been run. The server is built and tested locally, and not deployed.
