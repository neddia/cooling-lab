"""The troubleshooter's own small service. The browser calls it directly.

It reads the site server and asks the language model. It is not on the network
of the devices, the controller, the simulator or the fault panel.
"""

import asyncio
import logging
import os
import time
import uuid
from contextlib import asynccontextmanager

import anthropic
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from pydantic import BaseModel, Field

from services.troubleshooter.agent import MODEL, NoAnswer, Usage, ask
from services.troubleshooter.desk import Desk
from services.troubleshooter.source import LiveSite

log = logging.getLogger("troubleshooter")
# "claude-code": through tools/claude_worker.py and a Claude plan. "api": paid, with
# a key. A key alone never switches it to paid use.
WITH = os.environ.get("ASK_WITH") or "claude-code"
KEY = os.environ.get("ANTHROPIC_API_KEY", "")
CHOSEN = os.environ.get("ASK_MODEL") or MODEL
DAILY_USD = float(os.environ.get("ASK_DAILY_USD") or 1.0)
SCREEN_PORTS = [os.environ.get("WEB_PORT", "8080"), "5173"]  # 5173: `npm run dev`

site = LiveSite(os.environ.get("SITE_URL", "http://site:8000"))
client = anthropic.AsyncAnthropic(api_key=KEY, timeout=180) if KEY and WITH == "api" else None
desk = Desk()
asked: dict[str, dict] = {}  # the last few questions, newest last
spent = {"day": "", "usd": 0.0}
running: asyncio.Task | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    yield
    if running:
        running.cancel()


app = FastAPI(title="Troubleshooter", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[f"http://{host}:{port}" for host in ("127.0.0.1", "localhost") for port in SCREEN_PORTS],
    allow_methods=["GET", "POST"],
    allow_headers=["content-type"],
)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
if WITH != "api":
    app.include_router(desk.router)


class Question(BaseModel):
    question: str = Field(min_length=3, max_length=500)


def today() -> dict:
    """What was spent today. Kept in memory, so a restart forgets it."""
    if spent["day"] != time.strftime("%Y-%m-%d"):
        spent.update(day=time.strftime("%Y-%m-%d"), usd=0.0)
    return spent


@app.get("/status")
def status() -> dict:
    why = ""
    if WITH == "api" and not client:
        why = "No API key is set. Put ANTHROPIC_API_KEY in .env and start the stack again."
    elif WITH != "api" and not desk.staffed:
        why = "Claude Code isn't connected. On this PC, run: python3 tools/claude_worker.py"
    paid = {"spent_today_usd": round(today()["usd"], 3), "daily_limit_usd": DAILY_USD} if WITH == "api" else None
    return {"ready": not why, "why": why, "model": CHOSEN, "with": WITH, "paid": paid}


@app.post("/questions")
async def new_question(q: Question) -> dict:
    global running
    if why := status()["why"]:
        raise HTTPException(503, why)
    if running and not running.done():
        raise HTTPException(409, "It is still working on the last question.")
    if WITH == "api" and today()["usd"] >= DAILY_USD:
        raise HTTPException(429, f"Today's limit of ${DAILY_USD:.2f} is used up. ASK_DAILY_USD in .env sets it.")
    entry = {"id": str(uuid.uuid4()), "question": q.question, "asked_at": time.time(), "state": "working", "steps": [], "reply": None, "problem": None}
    asked[entry["id"]] = entry
    for old in list(asked)[:-20]:
        del asked[old]
    running = asyncio.create_task(work(entry))
    return entry


@app.get("/questions/{id}")
def one_question(id: str) -> dict:
    if id not in asked:
        raise HTTPException(404, "No such question. The service may have restarted.")
    return asked[id]


async def work(entry: dict) -> None:
    usage = Usage()

    async def on_step(step: dict) -> None:
        entry["steps"].append(step)

    try:
        if client:
            r = await ask(client, site, entry["question"], CHOSEN, usage, on_step)
        else:
            r = await desk.ask(site, entry["question"], CHOSEN, usage, on_step)
        cited = {e["reading"] for e in r.answer["evidence"]}
        entry["reply"] = r.answer | {
            "problems": r.problems, "models": sorted(r.models),
            # The words beside each citation come from the look-up, not from the model
            "facts": {id: f.text for id, f in r.ledger.facts.items() if id in cited},
        }  # fmt: skip
        entry["state"] = "done"
    except NoAnswer as err:
        entry.update(state="failed", problem=str(err))
    except anthropic.AuthenticationError:
        entry.update(state="failed", problem="The API key was refused.")
    except anthropic.RateLimitError:
        entry.update(state="failed", problem="The language model is busy. Try again in a minute.")
    except anthropic.APIStatusError as err:
        log.warning("the language model answered %s: %s", err.status_code, err.message)
        entry.update(state="failed", problem=f"The language model answered with an error ({err.status_code}).")
    except anthropic.APIConnectionError:
        entry.update(state="failed", problem="The language model can't be reached.")
    except Exception:
        log.exception("a question failed")
        entry.update(state="failed", problem="Something went wrong in the troubleshooter. See its log.")
    finally:
        if client:
            today()["usd"] += usage.usd
