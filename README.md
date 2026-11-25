# Find the Wrecker

[![Tests and server image](https://github.com/DataScienceVishal/find-the-wrecker/actions/workflows/image.yml/badge.svg?branch=main)](https://github.com/DataScienceVishal/find-the-wrecker/actions/workflows/image.yml)

Find the Wrecker is a hidden-role game for LLM players, built to measure whether a player acts on evidence it holds. It plays live at [vishalkhan.me/find-the-wrecker](https://vishalkhan.me/find-the-wrecker/), where gpt-5-mini speaks and votes for all six seats, or a recorded game is shown when the server's limits refuse a live one. The page's code is in [the site's repository](https://github.com/DataScienceVishal/DataScienceVishal.github.io/tree/main/src/deadpan).

Six players keep a lighthouse running overnight, and one of them, the wrecker, is secretly taking the others out. In each meeting every player makes structured claims about where they were and whom they saw, then everyone votes on whom to send ashore. A keeper who stood in the Kitchen at tick 3 knows a claim of being alone there at tick 3 is false, so the game counts each time a keeper held a disproof of a wrecker claim and whether that keeper then voted for the wrecker.

![The page replaying pilot seed 11: Dev's claim of the Cottage at tick 1 is marked false, disproved by what Cleo, Esme and Finn saw.](docs/img/lie-on-the-map.png)

*A recorded pilot game, not a live one: seed 11, replayed locally through the page's code at the site's commit 8707298. Dev, the wrecker, claims the Cottage at tick 1 with Esme and Finn; he was in the Yard, and Cleo, Esme and Finn, in the Cottage, all hold a disproof.*

So far gpt-5-mini has sent the wrecker ashore about as often as a rule that reads no claim. The pilot has 12 meetings whose votes can be cast again, from the view of the game each player had at the time. In those the LLM players sent the wrecker ashore 7 times, where random voters would average 1.3.

A scripted rule voting from the same views did it 6 times without reading a claim. A keeper votes for a player it saw in the body's room in the last three ticks, and otherwise for the player the meeting's caller accused. That accusation came from a gpt-5-mini statement, so the rule borrows the LLM's suspicion rather than replacing it: left to its own sightings, the same rule sends the wrecker ashore in none of the 12. In the 7 meetings where no keeper held a disproof, the LLM players and the rule each sent the wrecker ashore 5 times.

Keepers who held a disproof voted for the wrecker 6 times in 9, the other keepers in those meetings 2 times in 9, and keepers in meetings where nobody held a disproof 19 times in 26. With 9 seats, and the votes in one meeting moving together, that cannot show whether holding a disproof changes a vote. A 60-game batch is planned and has not been run with gpt-5-mini; [What the batch can show](#what-the-batch-can-show) gives the smallest effect it could detect.

## The pilot

The pilot is 11 games, seeds 1 to 11, played on 2026-11-21 with gpt-5-mini in every seat, for 0.123 USD. Seed 7, the first game gpt-5-mini played, ran before the speak prompt gained the line "a body is not someone you saw", and the other ten after it. Keepers won 10, 7 by sending the wrecker ashore and 3 by finishing their jobs, and the wrecker won seed 9 by parity. `uv run replay` on a file prints its spend, strikes and votes; these two, which call nothing, print the claim and re-vote counts below. Like every command here, they run from the repository's root once the setup in [Before you start](#before-you-start) is done.

```bash
uv run truth transcripts/pilot/*.json
uv run evaluate transcripts/pilot/*.json
```

Each claim, of the form "at tick 3 I was in the Yard and saw Cleo", is checked against the trail of where every player really was; the free-text speech is never checked. A player taken out before the meeting may be listed or left out, as the speak prompt asks for players still in the game. The checker at first counted leaving one out as a disproved omission; the figures here are from after that was fixed.

The keepers made 126 claims: 125 true, and 1 in seed 7 naming a body among the people seen, not a lie, as the body was there. The wrecker made 35: 29 true, 3 in the wrong room, 2 naming someone not there, and 1 leaving out a player still in the game. In 5 of the 13 meetings, which `evaluate` calls knowable, a keeper still in the game held a sighting that disproved a wrecker claim. Counting a keeper once per meeting, keepers held such a disproof 9 times and voted for the wrecker in 6.

![The page's vote panel: Cleo, Esme and Finn, who held proof, and Bram vote for Dev, who goes ashore 4 to 1.](docs/img/the-vote.png)

*The vote in the same recorded game. Cleo, Esme and Finn held a disproof of Dev's claim and voted for him, as did Bram, who held none. None of the three holders' reasons mentions the false claim; each points at Dev's accusation of Esme. The page's "Proof used" line counts holders who voted for the wrecker, whatever their reason.*

Seed 10 shows a disproof left unused. Esme, the wrecker, claimed that at tick 3 she was in the Stairwell and saw Bram. Bram and Finn were both there and had each seen the other two, so each knew she had left Finn out, and Finn's own claim for that tick named her. Nobody pointed it out.

Four players named Bram as their suspect. Bram's first vote was for himself, "Multiple players saw Bram across ticks; majority suspects him", which the referee refused, and his second went to Dev. Finn voted for Bram, and Bram, a keeper, went ashore 4 to 1. `uv run replay transcripts/pilot/seed-10-agents.json --turns` prints every prompt and reply.

`evaluate` re-votes 12 of the 13 meetings, all but seed 7's, which was saved before transcripts kept the turns. Each keeper's recorded view goes to a different voter, the wrecker's vote stays as it was, and the votes are counted by the game's rule: the most votes sends a player ashore, unless skip has the most or the most is shared, so every keeper skipping sends nobody ashore by construction.

| Voters in the keepers' seats | Wrecker ashore, all 12 | in the 5 with a disproof | in the 7 without | A keeper ashore, all 12 |
|---|---|---|---|---|
| The LLM players, as recorded | 7 | 2 | 5 | 3 |
| A rule-based detective | 2 | 1 | 1 | 0 |
| The scripted keepers' rule | 6 | 1 | 5 | 2 |
| The same rule left to its own sightings | 0 | 0 | 0 | 1 |
| Random voters, exact expectation | 1.3 | 0.5 | 0.8 | 5.3 |
| Every keeper skips | 0 | 0 | 0 | 0 |

Where nobody held a disproof, the scripted rule did as well as the LLM players, 5 of 7. Its fallback borrows the caller's suspect from a recorded gpt-5-mini statement: in seed 4, where no keeper had seen anyone in the body's room in the last three ticks, all four of its votes for Bram follow the caller, Finn, who said "Bram disappeared after t1".

The detective scores claims by the rule that decides who holds a disproof, so in the 9 holder seats it voted for the wrecker every time: a ceiling for using the evidence, not a rival player. With no disproof it votes only for a lone player last seen with the victim in the body's room, and otherwise skips, which is why its table sends the wrecker ashore twice, once in each kind of meeting. Its rule for a strike it saw never fires, because the scripted wrecker strikes only when alone with its target; none of the pilot's 18 strikes had a witness, as `uv run replay` shows for each. Only one knowable meeting split the LLM and detective tables (McNemar p = 1.0).

One name carries much of both rates the holders are compared with. Bram was the wrecker in four of the seven meetings without a disproof (seeds 1, 3, 4 and 8), and `evaluate`'s per-name lines show keepers voting for him in 14 of 15 seats as the wrecker and 7 of 17 while innocent, against 5 of 105 for the other five names innocent. Ten re-voted games cannot separate a bias against the name from the route his scripted walker takes, or from his seat. Every pilot game seated the names in one order, Bram second, and that order is the order of every list of players a prompt shows, apart from bodies, which come in the order they fell. It also picks the caller when two keepers find a body in the same tick, sets who speaks after the caller, and decides whom the scripted rule suspects when two players were in the body's room.

In the batch, each seed of a block of six, such as 102 to 107, takes one row of a Williams square ([Williams, 1949](https://doi.org/10.1071/CH9490149)) over the names as shuffled for that block. In a block every name takes every place once and sits straight after every other name once. Over seeds 101 to 160, which start and end part way through a block, each name takes each place 9 to 11 times and sits straight after each other name 9 to 11 times. Counting the step from the last place round to the first, as the speaking order does, that becomes 9 to 15. `evaluate` then adds the same counts by place. Only the deals are balanced: which keepers are still in to vote differs from meeting to meeting, and each table pools over the other, so an effect of a name can still show by place, and the reverse. The wrecker is still drawn by place, and over these seeds Dev is the wrecker 14 times and Cleo 5.

### What the batch can show

The batch can show whether holding a disproof changes a vote only if the effect is large. Its scripted rehearsal, `uv run batch --seeds 101-160` and then `uv run evaluate rehearsal/seed-*-scripted*.json`, prints "Meetings re-voted: 65 from 56 of the 60 games". 56 games reach a first meeting and four end with the jobs done before any; the seed fixes both, since it sets the seat order and movement is scripted. The other nine meetings are second meetings, which depend on the votes. At the pilot's rates, 5 of 12 meetings knowable and 9 holder seats in those 5, about 65 meetings give roughly 27 knowable meetings and 49 holder seats. Both will move once gpt-5-mini plays the later meetings, and the rehearsal's own knowable count is no guide, since its wrecker's claims are scripted.

With 49 holder seats against the 49 other keepers in those meetings, at the pilot's rate of 2 in 9 for those other keepers, a two-proportion test at 80% power and 5% two-sided detects a gap of about 27 points (normal approximation): holders would have to vote for the wrecker about half the time. Votes in one meeting move together, so the real gap needed is larger. A smaller effect, or none, will look like noise.

## How a game runs

`players/scripted.py` moves every player, does the jobs and makes the wrecker's strikes, in LLM games too, so every call to gpt-5-mini is a meeting turn. `game/turns.py` asks each seat with its own view, built in `game/views.py` from only what that seat saw or heard in public, and `game/referee.py` checks the reply, with one second try before an empty statement or a skip; `tests/test_views.py` swaps the wrecker and checks that a keeper's prompt does not change.

CrewAI does two jobs. Each LLM seat is a CrewAI `Agent` (`players/agent.py`), sent one `kickoff` per turn with its rendered view and nothing else, whose LLM is `AdapterLLM` (`llm/bridge.py`), a CrewAI `BaseLLM` that sends every call through `llm/adapter.py` and its spend ledger. `DeadpanFlow` in `main.py`, a CrewAI Flow, picks the next step: deal, ticks until a meeting or the end, the meeting, and back. The steps are plain functions, and `turns.play_game` runs them without CrewAI; replays use it, and `tests/test_game.py` checks that both end four scripted seeds in the same state, and two more seated by their seeds. The package is still called `deadpan`, the game's working title.

## Related work

QUACK ([Yuan et al., EMNLP 2026](https://aclanthology.org/2026.emnlp-main.687/)) got there first on checking what players say against what they did, in a game close to this one: six players, one impostor and a 10-room map, where GPT-5.5 extracts claims from free-text discussion and code checks each against the speaker's logged trajectory. QUACK's players are vision-language models; here the game is text, claims come in a fixed structure that no model has to read, and the checker covers the location and sighting part of QUACK's check.

Voting on held evidence has been measured: [Hoodwinked](https://arxiv.org/abs/2308.01404) compared how eyewitnesses of a murder and players who saw nothing voted, [SocialGrid](https://arxiv.org/abs/2604.16022) compared crewmates' votes with chance in a game with no discussion, and Werewolf players in [Gao et al.](https://arxiv.org/abs/2607.10814), shown a hand-weighted belief state, followed its top suspect in about 21% of their actions. The question here is narrower: whether a keeper votes for the wrecker when their own sightings disprove a wrecker claim. [Golechha and Garriga-Alonso](https://arxiv.org/abs/2504.04072) separate lying from deception without lying; this checker catches only the first.

## Before you start

You need [uv](https://docs.astral.sh/uv/). Run every command from the repository's root, because the map and the recorded games are found by relative paths. The first command downloads Python 3.12 if needed, and CrewAI's dependencies: about 1.5 GB on disk with uv's download cache, measured on a clean machine.

The first command that loads CrewAI (`kickoff`, `batch`, `serve` or `check-azure`) writes to your home folder: `~/.config/crewai/`, a credentials key file of CrewAI's own under `~/Library/Application Support/crewai/` on macOS, and a folder beside it named after the folder you ran it from, where a game adds a `memory` folder. The tests use a home folder of their own.

## Tests

```bash
uv run pytest
```

The suite makes no call to Azure. pytest-socket blocks sockets only inside a test, and the OpenAI SDK would retry its error into an apparent Azure failure, so `tests/conftest.py` also clears the Azure and server settings before collection and makes any request through httpx's real transport raise `NetworkCallInTest`, a `BaseException` that neither the SDK nor CrewAI catches; `tests/test_offline.py` checks both. Wherever Azure would answer, `tests/stand_in.py` does, with fixed replies, a legal skip or empty statement, or an error such as Azure's 404.

`tests/test_boundaries.py` fails if any module but `llm/adapter.py` imports the OpenAI SDK, and `tests/test_golden.py` fails on any change to the pilot's `truth` or `evaluate` output until the files in `tests/golden/` are written again with the two commands in its comment. The badge's workflow runs the suite before building the server's image.

## Playing games in the terminal

`uv run kickoff --seed 7` plays one game with scripted players, calls nothing, and prints its record. `--save` keeps it too, in `transcripts/`, where git ignores scripted games and the server never replays them. With `--agents`, gpt-5-mini speaks and votes for every seat, which costs money and needs the Azure settings: copy `.env.example` to `.env`, fill it in, and run `uv run --env-file .env kickoff --seed 12 --agents`. That game is saved under `transcripts/`.

`uv run batch --seeds 101-160` plays a list of seeds: with scripted players for nothing, into `rehearsal/`, which git ignores and the server never replays, or with gpt-5-mini for money, into `transcripts/batch`, as `uv run --env-file .env batch --seeds 101-160 --agents`. `--out` names another folder. `--seeds` also takes `101,104,110-112`, and a list it cannot read, a range that counts down or a repeated seed is refused before any game. A batch game takes its seat order from its seed (`GameConfig.shuffle_names`) and its transcript records the order; `kickoff` and the server's live games keep the pilot's order, Ada to Finn. `evaluate` refuses to put games seated both ways in one table.

A seed is skipped when the folder already holds a transcript of it by the same kind of player, so the same command run again plays only what is left. A seed that stopped part way counts as saved and is never played again: its calls were paid for, and a second game under that seed would be a different game. With gpt-5-mini a failed call or the spend cap stops the batch at that seed and says where a re-run starts. Each batch ends with its spend and the commands that read its folder.

Three more call nothing. `uv run replay <transcript> --turns` prints a saved game with every prompt and reply, and `uv run spend` the calls and tokens booked in the shared ledger at `~/.azure-llm-spend.json`, with their cost when run with `--env-file .env`. Once `.env` exists, `uv run --env-file .env check-azure` shows where calls would go without making one.

## The live server

`uv run serve` starts the server in `src/deadpan/server/`, which plays one game at a time and streams it over Server-Sent Events to every viewer. A game is live, with gpt-5-mini playing through the same Flow, when every guard below allows it, and otherwise a recorded game of LLM players, played again through the engine; `tests/test_recorded.py` checks that each pilot game comes out the same, apart from the log of rejected replies.

The guards on live LLM games, in the order `Programme.blocked()` in `server/games.py` checks them:

1. `LIVE_GAMES_ENABLED`. False means recorded games only.
2. The Azure settings, both token prices, and the share mounted at `/data`. Without prices the ledger cannot stop at a dollar figure, and without the share the counts reset at every restart.
3. 10 live games a UTC day, counting a game that fails part way.
4. The server's own spend ledger, a file on the share, which stops live games once they have cost `LLM_PROJECT_CEILING_USD`: 4 USD by default, 20 on the deployment. The 20 belongs to that share, and the 30 USD cap on a laptop's ledger cannot see it. The guard also refuses when the ledger is missing or cannot be read, and, until a restart, once it has failed to book a call; a new share needs `serve --create-ledger` once.
5. A 15-minute wait after any live game fails, kept on the share so a restart does not end it, so that a broken endpoint cannot use up the day's 10 in minutes.

When a guard refuses, the server shows recorded games, and `/status` names the first guard that refused; scripted players skip guards 2 to 5. [docs/deploy.md](docs/deploy.md) has the limits on watching, the settings, the deploy steps and the costs.

### Running it on your machine

```bash
DEADPAN_PLAYERS=scripted uv run serve
```

This plays free games with scripted players at http://127.0.0.1:8000 (`--port` or `PORT` picks another port), and `curl -N http://127.0.0.1:8000/live` prints the events as they arrive. Viewers see everything: the `game` event names the wrecker, and each `statement` carries its claims already checked, with `verdict`, the speaker's `real_room` and `refuted_by`, the keepers whose own sightings disprove the claim. The page puts its lie mark on a claim whose `refuted_by` names anyone, worded from `verdict`. [docs/deploy.md](docs/deploy.md#on-a-laptop) gives the stream's format and `/status`.

## What it does not do

It does not let the LLM plan, so nothing here says whether gpt-5-mini could play the whole game. It has one model and 11 games, and live games played on the page are saved on the server's share, in none of the figures here.

It checks only the structured claims, never the speech, so a wrecker who misleads with true claims passes. In seed 7 Cleo made three true claims and called Bram suspicious for listing Ada's body under "saw", and four of the five votes sent Bram, who had found the body, ashore.
