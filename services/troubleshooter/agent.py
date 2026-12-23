"""Asks the language model over the paid API, runs the look-ups it wants, and checks its answer.

    question -> model asks for look-ups -> tools.py reads, ledger.py numbers each fact
             -> model answers, citing the numbers -> ledger.py checks every one
             -> anything wrong goes back once to be put right

desk.py does the same through Claude Code, with a Claude plan and no API key.
"""

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from services.troubleshooter.ledger import Ledger
from services.troubleshooter.source import Source, Unavailable
from services.troubleshooter.tools import EQUIPMENT, POINTS, BadRequest, Tools

MODEL = "claude-opus-5-6"
EFFORT = "medium"
MAX_ROUNDS = 12  # of look-ups, before it must answer with what it has
MAX_TOKENS = 16_000

# Dollars per million tokens: input, output, cache write, cache read. December 2026.
PRICES = {
    "claude-opus-5-6": (4.0, 20.0, 5.0, 0.20),
    "claude-sonnet-5-6": (2.0, 10.0, 2.5, 0.10),
    "claude-haiku-5-5": (0.10, 0.50, 0.125, 0.01),
}

# Causes a cooling technician would consider. More than this lab can plant, so
# that the list doesn't give the game away.
CAUSES = {
    "fan_fail": "A CRAH fan has stopped or lost speed",
    "valve_stuck": "A chilled water valve is jammed and not where it says it is",
    "filter_clog": "A CRAH filter is clogged",
    "coil_fouled": "A CRAH coil is dirty and passes less heat",
    "sensor_drift": "A sensor reads wrong by a growing or steady amount",
    "sensor_frozen": "A sensor keeps repeating one number",
    "hot_air_leak": "Hot air gets around the racks into a cold aisle",
    "pump_wear": "The pump moves less water than its speed should give",
    "chiller_fault": "The chiller can't hold its water temperature, or stops",
    "power_meter_wrong": "A power meter reads wrong",
    "device_offline": "A device does not answer on the network, all or some of the time",
    "controls_unstable": "A control loop is hunting or badly tuned",
    "operator_override": "Someone has taken a command away from the controller",
    "high_load_or_weather": "Nothing is broken: the load or the weather is demanding",
    "other": "Something else. Say what in `why`.",
}
PLACES = [*EQUIPMENT, "HALL.A", "HALL.B"] + [id for id, p in POINTS.items() if p.device and not p.is_binary and not p.is_output]

SYSTEM = f"""You help the operator of a small data center find out what is wrong with its cooling. You can look things up. You cannot change anything: you have no way to send a command, acknowledge an alarm or clear one, so never say you did.

The plant: two server zones, A and B. Two air handlers, CRAH-1 (mostly zone A) and CRAH-2 (mostly zone B). One chiller, CH-1, and one chilled water pump, CHWP-1. Every reading reaches you through the controller and the site server.

Points: {", ".join(POINTS)}.

How to work
- Look before you answer. Ask for several look-ups at once when they don't depend on each other.
- An alarm or alert tells you where to look. It is not the cause. No alarm does not mean no problem: some problems trip nothing, and alerts can be false.
- Separate the cause from its effects. One cause can move many readings, and control loops push back.
- A sensor can be wrong. Check a surprising reading against others that should agree with it.
- Before you settle on a cause, look for a reading that would contradict it, and for another cause that fits as well.
- It is quite possible that nothing is wrong. Then say so.

How to answer
- Each fact you look up has a number, such as [R12]. Cite the number, in square brackets, for everything you say about the plant. Cite only facts you looked up in this conversation.
- In `evidence`, list each fact you cite once: its number, the figure you rely on exactly as shown (null if it isn't a number), and in a few words what it tells you. These are checked by a program against what you were shown.
- `verdict`: "problem" if something is wrong, "normal" if the plant is running as it should, "unsure" if the readings don't settle whether anything is wrong.
- `causes`: the most likely first, at most three. Leave it empty when nothing is wrong. `where` is the equipment, the zone, or for a faulty sensor the point itself.
- `confidence`: "high" only when the readings fit this cause and rule out the others. "medium" when it fits best but another remains possible. "low" for a lead worth checking.
- Say plainly what you can't tell, and why, in `not_sure`. Being unsure is a good answer when the readings don't settle it. A confident wrong answer sends someone to the wrong machine.
- `next_check`: the one thing a person could do or look at that would settle it best.
- Write `answer` for an operator: two to four plain sentences, the conclusion first.

The causes to choose from:
{chr(10).join(f"- {id}: {text}" for id, text in CAUSES.items())}"""


def _object(**properties) -> dict:
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


_TEXT = {"type": "string"}
ANSWER = _object(
    verdict={"type": "string", "enum": ["problem", "normal", "unsure"]},
    answer=_TEXT,
    causes={"type": "array", "items": _object(
        cause={"type": "string", "enum": list(CAUSES)}, where={"type": "string", "enum": PLACES},
        confidence={"type": "string", "enum": ["high", "medium", "low"]}, why=_TEXT)},
    evidence={"type": "array", "items": _object(
        reading=_TEXT, value={"anyOf": [{"type": "number"}, {"type": "null"}]}, says=_TEXT)},
    not_sure=_TEXT,
    next_check=_TEXT,
)  # fmt: skip


class NoAnswer(Exception):
    """The model gave nothing usable. The message is fit for the screen."""


@dataclass
class Reply:
    answer: dict
    problems: list[str]  # citations that are still wrong after a second try
    corrected: bool  # the first try had wrong citations
    ledger: Ledger
    steps: list[dict]
    models: set[str]
    usd: float


@dataclass
class Usage:
    usd: float = 0.0
    models: set[str] = field(default_factory=set)
    limits: dict = field(default_factory=dict)  # how full a Claude plan's limits are, if one was used

    def add(self, response) -> None:
        u = response.usage
        self.models.add(response.model)
        price = PRICES.get(response.model, PRICES[MODEL])
        tokens = (u.input_tokens, u.output_tokens, u.cache_creation_input_tokens or 0, u.cache_read_input_tokens or 0)
        self.usd += sum(n * p for n, p in zip(tokens, price)) / 1e6


async def ask(client, source: Source, question: str, model: str = MODEL, usage: Usage | None = None,
              on_step: Callable[[dict], Awaitable[None]] | None = None) -> Reply:  # fmt: skip
    """`usage` is filled in as it goes, so the cost is known even if this fails."""
    ledger, steps = Ledger(), []
    usage = usage or Usage()
    tools = Tools(source, ledger)
    messages = [{"role": "user", "content": question}]
    rounds, corrected = 0, False
    while True:
        response = await client.beta.messages.create(
            model=model, max_tokens=MAX_TOKENS, system=SYSTEM, tools=tools.specs, messages=messages,
            tool_choice={"type": "auto" if rounds < MAX_ROUNDS else "none"},
            output_config={"effort": EFFORT, "format": {"type": "json_schema", "schema": ANSWER}},
            cache_control={"type": "ephemeral"},
            # If a safety filter wrongly declines, another model takes over. Reply.models shows it.
            betas=["server-side-fallback-2026-07-01"], fallbacks="default",
        )  # fmt: skip
        usage.add(response)
        messages.append({"role": "assistant", "content": response.content})

        if response.stop_reason == "tool_use":
            rounds += 1
            results = []
            for block in response.content:
                if block.type != "tool_use":
                    continue
                step = {"tool": block.name, "input": block.input}
                steps.append(step)
                if on_step:
                    await on_step(step)
                results.append({"type": "tool_result", "tool_use_id": block.id} | await _look_up(tools, block.name, block.input))
            if rounds == MAX_ROUNDS:
                results.append({"type": "text", "text": "That was the last look-up. Answer now with what you have, and say what is still open."})
            messages.append({"role": "user", "content": results})
            continue

        if response.stop_reason != "end_turn":
            raise NoAnswer(f"The language model stopped without an answer ({response.stop_reason}).")
        text = [b.text for b in response.content if b.type == "text"]
        if not text:
            raise NoAnswer("The language model gave an empty answer.")
        try:
            answer = json.loads(text[-1])
        except ValueError as err:
            raise NoAnswer("The language model's answer could not be read.") from err
        problems = ledger.problems(answer)
        if problems and not corrected:
            corrected = True
            messages.append({"role": "user", "content": "A program checked your citations and found:\n- " + "\n- ".join(problems)
                             + "\nCorrect the answer. If a reading doesn't support a claim, change the claim."})  # fmt: skip
            continue
        return Reply(answer, problems, corrected, ledger, steps, usage.models, usage.usd)


async def _look_up(tools: Tools, name: str, args) -> dict:
    try:
        return {"content": await tools.run(name, args)}
    except (BadRequest, Unavailable) as err:
        return {"content": str(err), "is_error": True}
    except (TypeError, ValueError, AttributeError) as err:  # wrong kind of argument
        return {"content": f"Bad input: {err}", "is_error": True}
