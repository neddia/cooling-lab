import { useEffect, useState } from "react";

const SILENT_AFTER_MS = 5000;

/**
 * Live data from the site server.
 *
 * Returns { info, points, arrays, logic, alarms, detector, acknowledge, sentAt, receivedAt, controllerLink, siteLink }.
 * `alarms` and `detector` are null when what they say now is unknown. If the site server goes
 * quiet, every good value here turns stale, because nothing else could say so.
 */
export function useLive() {
  const [info, setInfo] = useState([]);
  const [snapshot, setSnapshot] = useState(null);
  const [alarms, setAlarms] = useState(null);
  const [arrays, setArrays] = useState({});
  const [logic, setLogic] = useState(null);
  const [detector, setDetector] = useState(null);
  const [receivedAt, setReceivedAt] = useState(0);
  const [now, setNow] = useState(Date.now());

  useEffect(() => {
    let socket, retry, closed = false;
    const connect = () => {
      fetch("/api/points").then((r) => r.json()).then(setInfo).catch(() => {});
      const scheme = location.protocol === "https:" ? "wss" : "ws";
      socket = new WebSocket(`${scheme}://${location.host}/ws`);
      socket.onmessage = (e) => {
        const message = JSON.parse(e.data);
        if (message.type === "alarms") setAlarms(message.alarms);
        if (message.type === "priority_arrays") setArrays(message.arrays);
        if (message.type === "logic") setLogic(message);
        if (message.type === "detector") setDetector(message);
        if (message.type !== "snapshot") return;
        setSnapshot(message);
        setReceivedAt(Date.now());
      };
      socket.onclose = () => {
        if (!closed) retry = setTimeout(connect, 2000);
      };
    };
    connect();
    const clock = setInterval(() => setNow(Date.now()), 1000);
    return () => {
      closed = true;
      clearTimeout(retry);
      clearInterval(clock);
      socket.close();
    };
  }, []);

  /** True if the site server took it. The screen never marks it by itself. */
  const acknowledge = async (id) => {
    try {
      const reply = await fetch(`/api/alarms/${encodeURIComponent(id)}/ack`, { method: "POST" });
      if (reply.ok) setAlarms((await reply.json()).alarms);
      return reply.ok;
    } catch {
      return false;
    }
  };

  const siteLink = snapshot !== null && now - receivedAt < SILENT_AFTER_MS;
  const points = { ...(snapshot?.points ?? {}) };
  if (!siteLink) {
    for (const id in points) {
      if (points[id].quality === "good") points[id] = { ...points[id], quality: "stale" };
    }
  }
  return { info, points, arrays, logic, alarms: siteLink ? alarms : null, detector: siteLink ? detector : null, acknowledge, sentAt: snapshot?.ts, receivedAt: receivedAt / 1000, siteLink, controllerLink: siteLink && snapshot.controller_link };
}
