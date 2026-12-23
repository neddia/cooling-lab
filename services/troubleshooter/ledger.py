"""Every fact the troubleshooter looks up gets a number here: R1, R2, R3...

An answer must cite these numbers, and the check is done by this file, not by
the language model. A made-up reading has no number, and a misquoted one
doesn't match.
"""

import re
from dataclasses import dataclass, field

CITED = re.compile(r"\bR\d+\b")


@dataclass
class Fact:
    id: str
    text: str  # in words, as shown to the model and beside the answer
    numbers: tuple[float, ...] = ()  # every number the fact holds
    past: bool = False  # from a past incident, so it says nothing about now


@dataclass
class Ledger:
    facts: dict[str, Fact] = field(default_factory=dict)

    def add(self, text: str, *numbers: float | None, past: bool = False) -> str:
        """Returns the line the model gets to see."""
        fact = Fact(f"R{len(self.facts) + 1}", text, tuple(n for n in numbers if n is not None), past)
        self.facts[fact.id] = fact
        return f"[{fact.id}] {text}"

    def problems(self, answer: dict) -> list[str]:
        """What is wrong with the citations of an answer. Empty is good."""
        wrong = []
        if not answer["evidence"]:
            wrong.append("The answer cites no reading.")
        for e in answer["evidence"]:
            fact = self.facts.get(e["reading"])
            if fact is None:
                wrong.append(f"{e['reading']} was never looked up.")
            elif e["value"] is not None and not any(same(e["value"], n) for n in fact.numbers):
                wrong.append(f"{e['reading']} does not say {e['value']:g}. It says: {fact.text}")
        listed = {e["reading"] for e in answer["evidence"]}
        for cause in answer["causes"]:
            cited = [self.facts[id] for id in CITED.findall(cause["why"]) if id in self.facts]
            if not CITED.findall(cause["why"]):
                wrong.append(f"No reading is cited for the cause {cause['cause']} at {cause['where']}.")
            elif cited and all(f.past for f in cited):
                wrong.append(f"The cause {cause['cause']} at {cause['where']} rests on past incidents alone. Cite a reading from now as well.")
        for id in sorted(set(CITED.findall(" ".join([answer["answer"], *(c["why"] for c in answer["causes"])]))) - listed):
            wrong.append(f"{id} is cited in the text but is missing from the evidence list.")
        return wrong


def same(quoted: float, real: float) -> bool:
    """Equal, allowing for rounding to as many decimals as were quoted."""
    decimals = len(f"{quoted:.6f}".rstrip("0").split(".")[1])
    return abs(quoted - real) <= 0.5 * 10**-decimals + 1e-6
