#!/usr/bin/env python3
"""Lets the AI troubleshooter think with Claude Code on this PC, signed in to
your own Claude plan. No API key, and nothing is billed per question.

    ASK_PORT=8070 python3 tools/claude_worker.py

Leave it running while you use the Ask tab. It fetches questions from the
troubleshooter and starts `claude -p` for each one. That Claude

- gets none of Claude Code's own tools: no files, no shell, no web,
- starts in an empty folder, with no project instructions, memory or settings,
- never sees an API key, and is stopped if it would run into paid extra usage.

Before each answer it checks what Claude Code says it started with, and stops it
if anything differs. It never reads your sign-in: Claude Code does that itself.
Use it for yourself only. Other people should use their own plan or an API key.
"""

import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

DESK = f"http://127.0.0.1:{os.environ.get('ASK_PORT', '8070')}"
AT_ONCE = int(os.environ.get("ASK_AT_ONCE", "1"))
KEEP = ("HOME", "PATH", "USER", "LANG", "TERM", "TMPDIR")  # everything else stays behind, API keys included


def clean_environment() -> dict:
    return {k: os.environ[k] for k in KEEP if k in os.environ} | {
        "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1", "ENABLE_CLAUDEAI_MCP_SERVERS": "false"}  # fmt: skip


def command(job: dict, claude: str = "claude") -> list[str]:
    plant = {"mcpServers": {"plant": {"type": "http", "url": f"{DESK}/mcp/{job['id']}"}}}
    return [
        claude, "-p", "--restricted",
        "--tools", "",  # none of its own
        "--strict-mcp-config", "--mcp-config", json.dumps(plant),
        "--setting-sources", "", "--disable-slash-commands", "--no-chrome", "--no-session-persistence",
        "--permission-mode", "dontAsk", "--allowedTools", ",".join(f"mcp__plant__{t}" for t in job["tools"]),
        "--system-prompt", job["system"], "--model", job["model"], "--effort", job["effort"],
        "--output-format", "stream-json", "--verbose",
    ]  # fmt: skip


def not_as_agreed(start: dict, job: dict) -> str:
    """What is wrong with how Claude Code started. Empty is good."""
    expected = {f"mcp__plant__{t}" for t in job["tools"]}
    if extra := set(start.get("tools", ["unknown"])) - expected:
        return f"Claude Code started with tools it must not have: {', '.join(sorted(extra))}"
    if others := [s["name"] for s in start.get("mcp_servers", []) if s["name"] != "plant"]:
        return f"Claude Code started with other connections: {', '.join(others)}"
    if start.get("apiKeySource") != "none":
        return f"Claude Code would use an API key ({start.get('apiKeySource')}), which costs money"
    return ""


def answer(job: dict) -> dict:
    report = {"usd": 0.0, "models": [], "limits": {}, "problem": ""}
    with tempfile.TemporaryDirectory(prefix="troubleshooter-") as empty:
        p = subprocess.Popen(command(job), cwd=empty, env=clean_environment(), text=True,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)  # fmt: skip
        timer = threading.Timer(job["time_limit_s"], p.kill)
        timer.start()
        errors: list[str] = []
        reader = threading.Thread(target=lambda: errors.append(p.stderr.read()))
        reader.start()
        checked = finished = False
        try:
            p.stdin.write(job["question"])
            p.stdin.close()
            for line in p.stdout:
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if event.get("type") == "system" and event.get("subtype") == "init":
                    checked = True
                    if wrong := not_as_agreed(event, job):
                        report["problem"] = wrong + ". It was stopped."
                        break
                elif event.get("type") == "rate_limit_event":
                    info = event.get("rate_limit_info", {})
                    report["limits"] = {name: w.get("utilization") for name, w in info.get("unifiedWindows", {}).items()}
                    if info.get("isUsingOverage"):  # past the plan's limit, use is billed
                        report["problem"] = "Your Claude plan's limit is reached and extra usage would cost money. It was stopped."
                        break
                elif event.get("type") == "result":
                    finished = True
                    report["usd"] = event.get("total_cost_usd") or 0.0
                    report["models"] = sorted(event.get("modelUsage", {}))
                    used = event.get("usage") or {}
                    print(f"{event.get('num_turns')} turns, tokens: {used.get('input_tokens')} new, {used.get('cache_creation_input_tokens')} stored, "
                          f"{used.get('cache_read_input_tokens')} read again, {used.get('output_tokens')} written.", flush=True)  # fmt: skip
                    if event.get("is_error"):
                        report["problem"] = f"Claude Code: {str(event.get('result') or event.get('subtype'))[:300]}"
        finally:
            timer.cancel()
            p.kill()
            p.wait()
            reader.join()
        if not report["problem"] and not (checked and finished):
            report["problem"] = f"Claude Code stopped early. {''.join(errors)[-300:]}".strip()
    return report


def post(path: str, body: dict | None = None) -> dict:
    request = urllib.request.Request(DESK + path, json.dumps(body or {}).encode(), {"content-type": "application/json"})
    with urllib.request.urlopen(request, timeout=10) as r:
        return json.load(r)


def check_sign_in() -> None:
    if not shutil.which("claude"):
        sys.exit("Claude Code is not installed on this PC: https://code.claude.com/docs/en/setup")
    out = subprocess.run(["claude", "auth", "status"], env=clean_environment(), capture_output=True, text=True).stdout
    try:
        status = json.loads(out)
    except ValueError:
        status = {}
    if not status.get("loggedIn") or status.get("authMethod") != "claude.ai":
        sys.exit("Claude Code is not signed in to a Claude plan. Run `claude` and use /login.")
    print(f"Claude Code is signed in to a Claude plan ({status.get('subscriptionType')}).", flush=True)


def main() -> None:
    check_sign_in()
    free: queue.Queue = queue.Queue()
    for _ in range(AT_ONCE):
        free.put(None)

    def work(job: dict) -> None:
        began, report = time.time(), {"problem": "The worker failed. See its window."}
        try:
            report = answer(job)
        finally:
            print(f"answered in {time.time() - began:.0f} s. {report['problem']}", flush=True)
            for _ in range(5):
                try:
                    post(f"/work/{job['id']}/done", report)
                    break
                except OSError:
                    time.sleep(2)
            free.put(None)

    was_up = None
    while True:
        up, job = True, {"id": None}
        try:
            if free.empty():
                time.sleep(1)
                continue
            job = post("/work")
        except (OSError, ValueError):
            up = False
        if up != was_up:
            print("Waiting for questions." if up else f"No troubleshooter at {DESK}. Trying again.", flush=True)
            was_up = up
        if job["id"]:
            free.get()
            threading.Thread(target=work, args=(job,)).start()
        else:
            time.sleep(2)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
