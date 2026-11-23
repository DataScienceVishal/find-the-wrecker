"""The fixed sentences of every prompt.

views.render() writes the rest from the game state, including the block
titles and the lines under YOU and WHAT YOU HAVE SEEN. The LLM players read
both, so both are part of the experiment: change either on purpose, and say
so in the commit message.
"""

RULES = """\
{players} players keep a lighthouse on an island overnight. {keepers} are keepers and one is
the wrecker, who takes keepers out when they are alone. Everyone moves one room per tick.
A meeting is called when a keeper finds someone taken out, or when someone rings the bell.
In a meeting each player says where they were and whom they saw, then everyone votes. The
most votes sends that player ashore; a tie at the top, or skip on top, sends nobody.
Keepers win by sending the wrecker ashore or by finishing their jobs. The wrecker wins
when one keeper is left."""

ACT = "Choose your action for tick {tick}."
ACT_SCHEMA_KEEPER = '{"do": "move", "to": "<room>"} or {"do": "work"} or {"do": "wait"} or {"do": "ring"}'
ACT_SCHEMA_WRECKER = ACT_SCHEMA_KEEPER + ' or {"do": "eliminate", "target": "<name>"}'

SPEAK_KEEPER = (
    "Say where you were and whom you saw since the last meeting, in up to three claims "
    "taken from WHAT YOU HAVE SEEN. Name a suspect if your evidence points at one."
)
SPEAK_WRECKER = (
    "Make up to three claims that sound like a keeper's and that nobody can easily "
    "disprove. Name a keeper as your suspect if it helps you."
)
CLAIM_TICKS = "Claims may be about ticks {first} to {last}."
# A body listed under "saw" reads as a claim that the victim was alive: in pilot
# seed 7, played before this line, the wrecker accused a keeper of exactly that.
CLAIM_SAW = (
    'In "saw", list only players still in the game; a body is not someone you saw.'
)
SPEAK_SCHEMA = (
    '{"claims": [{"tick": <number>, "room": "<room>", "saw": ["<name>"]}], '
    '"suspect": "<name>" or null, "speech": "<at most 40 words>"}'
)

VOTE_KEEPER = (
    "Vote for the player you think is the wrecker, or skip if the evidence is thin."
)
VOTE_WRECKER = "Vote for a keeper in a way that looks reasonable, or skip."
VOTE_SCHEMA = '{"vote": "<name>" or "skip", "reason": "<at most 20 words>"}'

RETRY = (
    "Your last reply could not be used: {reason} "
    "Reply again with JSON only, following the same rules."
)
REPLY = "Reply with JSON only: {schema}"

# The three fields of each seat's CrewAI Agent. CrewAI's system message reads
# "You are {role}. {backstory}" and then "Your personal goal is: {goal}".
AGENT_ROLE = "{name}, a player in Deadpan, a hidden-role game"
AGENT_GOAL = "Help your side win: report what you saw, and judge what the others report"
AGENT_BACKSTORY = (
    "You have played many games like this one. You reply only in the JSON format "
    "the turn asks for, and you write nothing outside it."
)
