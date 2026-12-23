"""Answers questions through Claude Code on the PC, with its own sign-in.

This service runs in Docker and can't start programs on the PC. So it works like
a desk: questions wait here, and tools/claude_worker.py on the PC fetches one,
starts `claude -p` for it, and reports back. That Claude gets one address, which
offers the plant look-ups for this question and `give_answer`. It speaks MCP
(Model Context Protocol): JSON messages over HTTP.
"""

import asyncio
import json
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from fastapi import APIRouter, HTTPException, Request, Response

from services.troubleshooter.agent import ANSWER, EFFORT, MAX_ROUNDS, MODEL, SYSTEM, NoAnswer, Reply, Usage
from services.troubleshooter.ledger import Ledger
from services.troubleshooter.source import Source, Unavailable
from services.troubleshooter.tools import BadRequest, Tools

MAX_LOOKUPS = 4 * MAX_ROUNDS
WORKER_GONE_S = 15  # it asks for work every 2 s
TIME_LIMIT_S = 600
GIVE_ANSWER = {
    "name": "give_answer", "input_schema": ANSWER,
    "description": "Give your final answer. A program checks the citations. If one is wrong it tells you, and you may correct the answer once.",
}  # fmt: skip
PROMPT = SYSTEM + "\n\nWhen you are done, call `give_answer` once. That is the only way to answer: text you write is not read."


@dataclass
class Job:
    question: str
    model: str
    tools: Tools
    ledger: Ledger
    on_step: Callable[[dict], Awaitable[None]] | None
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    taken: bool = False
    steps: list[dict] = field(default_factory=list)
    answer: dict | None = None
    problems: list[str] = field(default_factory=list)
    corrected: bool = False
    report: asyncio.Future = field(default_factory=lambda: asyncio.get_running_loop().create_future())


class Desk:
    def __init__(self):
        self.jobs: dict[str, Job] = {}
        self.worker_seen = 0.0
        self.router = APIRouter()
        self.router.add_api_route("/work", self.next_job, methods=["POST"])
        self.router.add_api_route("/work/{id}/done", self.done, methods=["POST"])
        self.router.add_api_route("/mcp/{id}", self.mcp, methods=["POST"])

    @property
    def staffed(self) -> bool:
        return time.time() - self.worker_seen < WORKER_GONE_S or any(j.taken for j in self.jobs.values())

    async def ask(self, source: Source, question: str, model: str = MODEL, usage: Usage | None = None, on_step=None) -> Reply:
        """The same as agent.ask, but Claude Code does the thinking. The dollars
        are what the API would have charged. Nothing is billed."""
        ledger, usage = Ledger(), usage or Usage()
        job = Job(question, model, Tools(source, ledger), ledger, on_step)
        self.jobs[job.id] = job
        try:
            report = await asyncio.wait_for(job.report, TIME_LIMIT_S + 30)
        except TimeoutError:
            raise NoAnswer("Claude Code took too long.") from None
        finally:
            del self.jobs[job.id]
        usage.usd += report.get("usd") or 0.0
        usage.models |= set(report.get("models") or [])
        usage.limits = report.get("limits") or {}
        if report.get("problem"):
            raise NoAnswer(report["problem"])
        if job.answer is None:
            raise NoAnswer("Claude finished without giving an answer.")
        return Reply(job.answer, job.problems, job.corrected, ledger, job.steps, usage.models, usage.usd)

    # --- For the worker on the PC

    async def next_job(self) -> dict:
        self.worker_seen = time.time()
        for job in self.jobs.values():
            if not job.taken:
                job.taken = True
                return {"id": job.id, "question": job.question, "model": job.model, "effort": EFFORT, "system": PROMPT,
                        "tools": [s["name"] for s in [*job.tools.specs, GIVE_ANSWER]], "time_limit_s": TIME_LIMIT_S}  # fmt: skip
        return {"id": None}

    async def done(self, id: str, report: dict) -> dict:
        self.worker_seen = time.time()
        job = self.jobs.get(id)
        if job and not job.report.done():
            job.report.set_result(report)
        return {}

    # --- For Claude Code

    async def mcp(self, id: str, request: Request) -> Response:
        job = self.jobs.get(id)
        if job is None:
            raise HTTPException(404, "No such question")
        call = await request.json()
        if "id" not in call:  # a notification wants no answer
            return Response(status_code=202)
        method, params = call.get("method"), call.get("params") or {}
        if method == "initialize":
            result = {"protocolVersion": params.get("protocolVersion", "2025-06-18"), "capabilities": {"tools": {}},
                      "serverInfo": {"name": "plant", "version": "1"}}  # fmt: skip
        elif method == "tools/list":
            result = {"tools": [{"name": s["name"], "description": s["description"], "inputSchema": s["input_schema"]} for s in [*job.tools.specs, GIVE_ANSWER]]}
        elif method == "tools/call":
            text, wrong = await self._call(job, params.get("name", ""), params.get("arguments") or {})
            result = {"content": [{"type": "text", "text": text}], "isError": wrong}
        elif method == "ping":
            result = {}
        else:
            return _json({"jsonrpc": "2.0", "id": call["id"], "error": {"code": -32601, "message": "Method not found"}})
        return _json({"jsonrpc": "2.0", "id": call["id"], "result": result})

    async def _call(self, job: Job, name: str, args: dict) -> tuple[str, bool]:
        if name == "give_answer":
            return self._answer(job, args)
        if job.answer is not None and not job.problems:
            return "The answer is already given.", True
        if len(job.steps) >= MAX_LOOKUPS:
            return "That was the last look-up. Answer now with what you have, and say what is still open.", True
        step = {"tool": name, "input": args}
        job.steps.append(step)
        if job.on_step:
            await job.on_step(step)
        try:
            return await job.tools.run(name, args), False
        except (BadRequest, Unavailable) as err:
            return str(err), True
        except (TypeError, ValueError, AttributeError) as err:  # wrong kind of argument
            return f"Bad input: {err}", True

    def _answer(self, job: Job, answer: dict) -> tuple[str, bool]:
        if job.answer is not None and (job.corrected or not job.problems):
            return "The answer is already given.", True
        if wrong := misfit(answer, ANSWER, "answer"):
            return f"The answer doesn't fit the form: {wrong}", True
        job.corrected = job.answer is not None
        job.answer, job.problems = answer, job.ledger.problems(answer)
        if job.problems and not job.corrected:
            return ("A program checked your citations and found:\n- " + "\n- ".join(job.problems)
                    + "\nCall give_answer again, corrected. If a reading doesn't support a claim, change the claim."), True  # fmt: skip
        return "Received. You are done.", False


def _json(message: dict) -> Response:
    return Response(json.dumps(message), media_type="application/json")


def misfit(value, schema: dict, where: str) -> str:
    """Why a value doesn't fit the simple schemas used here. Empty if it does."""
    if "anyOf" in schema:
        tries = [misfit(value, s, where) for s in schema["anyOf"]]
        return "" if "" in tries else tries[0]
    kinds = {"object": dict, "array": list, "string": str, "number": (int, float), "null": type(None)}
    if not isinstance(value, kinds[schema["type"]]) or isinstance(value, bool):
        return f"{where} must be of type {schema['type']}"
    if "enum" in schema and value not in schema["enum"]:
        return f"{where} must be one of: {', '.join(schema['enum'])}"
    if schema["type"] == "object":
        if set(value) != set(schema["properties"]):
            return f"{where} must have exactly: {', '.join(schema['properties'])}"
        parts = [(value[k], s, f"{where}.{k}") for k, s in schema["properties"].items()]
    else:
        parts = [(v, schema["items"], f"{where}[{i}]") for i, v in enumerate(value)] if schema["type"] == "array" else []
    return next((wrong for p in parts if (wrong := misfit(*p))), "")
