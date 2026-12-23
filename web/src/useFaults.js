import { useCallback, useEffect, useState } from "react";

let base = null; // where the fault panel is, once the site server has told us

async function call(method, path = "", body) {
  if (!base) {
    const config = await fetch("/api/config").then((r) => r.json());
    base = `http://${location.hostname}:${config.fault_panel_port}/faults`;
  }
  const reply = await fetch(base + path, {
    method,
    ...(body && { headers: { "content-type": "application/json" }, body: JSON.stringify(body) }),
  });
  const answer = await reply.json();
  if (!reply.ok) throw new Error(typeof answer.detail === "string" ? answer.detail : "The fault panel refused that.");
  return answer;
}

/**
 * The fault buttons. The browser talks to the fault panel directly, so the site
 * server, with its alarms and detector, never learns what was broken. Keep it so:
 * nothing from here may be sent to the site server.
 *
 * Use it only while a view that shows faults is open.
 */
export function useFaults() {
  const [faults, setFaults] = useState(null);
  const [problem, setProblem] = useState(null);

  const send = useCallback(async (...request) => {
    try {
      setFaults(await call(...request));
      setProblem(null);
      return true;
    } catch (err) {
      setProblem(err instanceof TypeError ? "The fault panel isn't answering." : err.message);
      return false;
    }
  }, []);

  useEffect(() => {
    let current = true, again;
    const load = async () => {
      try {
        const answer = await call("GET");
        if (current) { setFaults(answer); setProblem(null); }
      } catch (err) {
        if (current) { setFaults(null); setProblem(err instanceof TypeError ? "The fault panel isn't answering." : err.message); }
      }
      if (current) again = setTimeout(load, 1000);
    };
    load();
    return () => { current = false; clearTimeout(again); };
  }, []);

  return {
    faults, problem,
    start: (fault) => send("POST", "", fault),
    clear: (id) => send("DELETE", id ? `?id=${encodeURIComponent(id)}` : ""),
  };
}
