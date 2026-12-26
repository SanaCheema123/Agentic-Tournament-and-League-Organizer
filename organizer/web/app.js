"use strict";

const view = document.getElementById("view");
const escapes = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
const esc = (t) => String(t ?? "").replace(/[&<>"']/g, (c) => escapes[c]);
const DAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];
const WEEK = [["mon", "Mon"], ["tue", "Tue"], ["wed", "Wed"], ["thu", "Thu"], ["fri", "Fri"], ["sat", "Sat"], ["sun", "Sun"]];
const FORMAT = { round_robin: "Round robin", knockout: "Knockout", ladder: "Ladder" };
const urdu = /[\u0600-\u06FF]/;
let info = null;

async function api(path, data, method) {
  let reply;
  try {
    reply = await fetch(path, data === undefined && !method ? {} : {
      method: method || "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data || {}) });
  } catch { throw new Error("The organiser server is not running. Start it again and reload this page."); }
  const body = await reply.json().catch(() => ({ error: "The server sent an unreadable answer. Check its window." }));
  if (!reply.ok) throw new Error(body.error || "The request failed.");
  return body;
}
function toast(text) {
  const box = document.getElementById("toast");
  box.textContent = text; box.hidden = false;
  clearTimeout(toast.t); toast.t = setTimeout(() => { box.hidden = true; }, 4000);
}
const fail = (box, error) => { box.innerHTML = `<p class="message error" role="alert">${esc(error.message)}</p>`; };
const day = (iso) => { const d = new Date(iso.slice(0, 10) + "T12:00"); return `${DAYS[d.getDay()]} ${d.getDate()} ${d.toLocaleString("en", { month: "long" })}`; };
const shortDay = (iso) => { const d = new Date(iso.slice(0, 10) + "T12:00"); return `${DAYS[d.getDay()].slice(0, 3)} ${d.getDate()} ${d.toLocaleString("en", { month: "short" })}`; };
const when = (iso) => iso ? `${shortDay(iso)}, ${iso.slice(11, 16)}` : "no time yet";
const addDays = (iso, n) => { const d = new Date(iso + "T12:00"); d.setDate(d.getDate() + n); return d.toISOString().slice(0, 10); };
const versus = (m) => `${esc(m.a_name || "to be decided")} v ${esc(m.b_name || "to be decided")}`;
const text = (t) => `<span${urdu.test(t) ? ' lang="ur"' : ""}>${esc(t)}</span>`;

async function refreshCounts() {
  info = await api("/api/overview");
  document.getElementById("club").textContent = info.club.club_name;
  document.title = `${info.club.club_name} organiser`;
  for (const [id, n] of [["pending", info.pending], ["outbox", info.outbox]]) {
    const el = document.getElementById(id); el.textContent = n; el.hidden = !n;
  }
}

/* ---------------------------------------------------------------- Proposals */

function proposalCard(p) {
  const plan = p.plan, state = p.status;
  const changes = plan.kind === "change" ? plan.updates.map((u) => `<div class="change"><span><b>${esc(u.label)}</b><br><span class="soft small">${esc(u.players)}</span></span>
      <span class="from">${esc(when(u.old_start))}${u.old_court ? `, ${esc(u.old_court)}` : ""}</span><span class="arrow" aria-hidden="true">→</span>
      <span class="to${u.start === null ? " none" : ""}">${u.status === "walkover" ? `Walkover, ${esc(u.score)}` : u.start === null ? "Waiting for a new time" : `${esc(when(u.start))}, ${esc(u.new_court)}`}</span></div>`).join("")
    : `<p class="soft">${plan.matches.filter((m) => m.start).length} matches with a court and time${plan.matches.some((m) => m.status === "bye") ? `, ${plan.matches.filter((m) => m.status === "bye").length} byes` : ""}.</p>
       <details><summary>See every match</summary><div class="scroll"><table class="list"><tbody>${plan.matches.filter((m) => m.status !== "bye").map((m) =>
        `<tr><td>${esc(m.label)}</td><td class="n">${esc(when(m.start))}</td><td>${esc(info.courts.find((c) => c.id === m.court_id)?.name || "")}</td></tr>`).join("")}</tbody></table></div></details>`;
  const waiting = plan.unscheduled.length ? `<div class="note warn">${plan.unscheduled.length} without a time: ${plan.unscheduled.slice(0, 3).map((u) => `${esc(u.label)} (${esc(u.reason)})`).join("; ")}${plan.unscheduled.length > 3 ? "…" : ""}</div>` : "";
  const notes = plan.messages.length ? `<details><summary>${plan.messages.length} messages to players</summary>${plan.messages.map((m) =>
    `<div class="note"><b>${esc(m.player)}</b><br>${text(m.text)}</div>`).join("")}</details>` : "";
  return `<section class="panel proposal ${state}" data-proposal="${p.id}"><div class="head" style="margin-bottom:6px"><h3>${esc(p.summary)}</h3>
      <span class="status">${state === "pending" ? "Waiting for you" : state === "applied" ? "Applied" : "Discarded"}</span></div>
    ${plan.solver ? `<p class="soft small">Planned with the ${esc(plan.solver)}. Nothing changes until you apply it.</p>` : ""}
    ${changes}${waiting}${notes}
    ${state === "pending" ? `<div class="actions" style="margin-top:14px"><button class="primary" data-apply="${p.id}">Apply</button><button data-discard="${p.id}">Discard</button></div>` : ""}</section>`;
}

function bindProposals(root, after) {
  root.querySelectorAll("[data-apply],[data-discard]").forEach((b) => b.addEventListener("click", async () => {
    const id = b.dataset.apply || b.dataset.discard, apply = Boolean(b.dataset.apply);
    b.disabled = true;
    try {
      const p = await api(`/api/proposals/${id}/${apply ? "apply" : "discard"}`, {});
      b.closest("[data-proposal]").outerHTML = proposalCard(p);
      toast(apply ? `Applied. ${p.plan.messages.length} messages are ready under Messages.` : "Discarded.");
      await refreshCounts();
      if (after) after(p);
    } catch (error) { toast(error.message); b.disabled = false; }
  }));
}

async function showProposal(box, promise, after) {
  box.innerHTML = `<p class="soft message">Finding courts and times…</p>`;
  try {
    const p = await promise;
    box.innerHTML = proposalCard(p);
    bindProposals(box, after);
    await refreshCounts();
    box.scrollIntoView({ block: "nearest" });
  } catch (error) { fail(box, error); }
}

/* -------------------------------------------------------------------- Today */

function board(matches, date) {
  const courts = info.courts, todays = matches.filter((m) => m.start.startsWith(date));
  const times = [...new Set(todays.map((m) => m.start.slice(11, 16)))].sort();
  if (!times.length) return `<p class="soft message">No matches on ${esc(day(date))}.</p>`;
  return `<div class="board"><table><thead><tr><th></th>${courts.map((c) => `<th>${esc(c.name)}<br><span class="soft small">${c.indoor ? "indoor" : "outdoor"}</span></th>`).join("")}</tr></thead><tbody>
    ${times.map((t) => `<tr><td class="time">${t}</td>${courts.map((c) => {
      const m = todays.find((x) => x.court_id === c.id && x.start.slice(11, 16) === t);
      return `<td>${m ? `<a class="chip${c.indoor ? " indoor" : ""}" href="#event/${m.event_id}"><b>${versus(m)}</b><span class="soft">${esc(m.event)}, ${esc(m.label)}</span></a>` : ""}</td>`;
    }).join("")}</tr>`).join("")}</tbody></table></div>`;
}

function showToday() {
  const tomorrow = addDays(info.today, 1);
  view.innerHTML = `<div class="head"><div><h1>${esc(day(info.today))}</h1>
      <p class="soft">${info.matches.filter((m) => m.start.startsWith(info.today)).length} matches today, ${info.matches.filter((m) => m.start.startsWith(tomorrow)).length} tomorrow${info.waiting ? `, ${info.waiting} still waiting for a time` : ""}.</p></div>
      <div class="actions"><button id="weather">Check the rain forecast</button><a class="button primary" href="#assistant">Ask the assistant</a></div></div>
    <div id="forecast"></div>
    <div class="tabs" role="group" aria-label="Day"><button aria-pressed="true" data-day="${info.today}">Today</button><button aria-pressed="false" data-day="${tomorrow}">Tomorrow</button></div>
    <section class="panel" id="board">${board(info.matches, info.today)}</section>
    <div class="grid" style="margin-top:20px">
      <section class="panel stack"><h2>Something happened</h2><p class="soft small">Each form prepares a proposal. Nothing changes until you apply it.</p>
        <div class="tabs" role="group" aria-label="Kind of change">${[["rain", "Rain"], ["court", "Court closed"], ["absence", "Player unavailable"]].map(([k, t], i) =>
          `<button data-kind="${k}" aria-pressed="${i === 0}">${t}</button>`).join("")}</div>
        <form id="disrupt" class="stack"></form><div id="result"></div></section>
      <section class="panel"><h2>Recent activity</h2>${info.log.length ? `<table class="list"><tbody>${info.log.map((l) =>
        `<tr><td class="n soft">${esc(l.time.slice(5, 16))}</td><td>${esc(l.text)}</td></tr>`).join("")}</tbody></table>` : `<p class="soft">Nothing yet.</p>`}</section></div>`;
  view.querySelectorAll("[data-day]").forEach((b) => b.addEventListener("click", () => {
    view.querySelectorAll("[data-day]").forEach((o) => o.setAttribute("aria-pressed", String(o === b)));
    document.getElementById("board").innerHTML = board(info.matches, b.dataset.day);
  }));
  const form = document.getElementById("disrupt"), result = document.getElementById("result");
  const players = api("/api/players");
  const draw = async (kind) => {
    const dayField = `<label>Day<input type="date" name="day" value="${info.today}" required></label>`;
    const hours = `<label>From<input type="time" name="start" value="14:00"></label><label>To<input type="time" name="end" value="18:00"></label>`;
    if (kind === "rain") form.innerHTML = `<div class="fields">${dayField}${hours}</div><p class="soft small">Matches on outdoor courts in these hours move to indoor courts or other times.</p>`;
    if (kind === "court") form.innerHTML = `<div class="fields"><label>Court<select name="court_id">${info.courts.map((c) => `<option value="${c.id}">${esc(c.name)}</option>`).join("")}</select></label>${dayField}${hours}</div>`;
    if (kind === "absence") {
      const list = (await players).filter((p) => p.active);
      form.innerHTML = `<div class="fields"><label>Player<select name="player_id">${list.map((p) => `<option value="${p.id}">${esc(p.name)}</option>`).join("")}</select></label>
        <label>First day<input type="date" name="first_day" value="${info.today}"></label><label>Last day<input type="date" name="last_day" value="${addDays(info.today, 7)}"></label></div>`;
    }
    form.insertAdjacentHTML("beforeend", `<div class="actions"><button class="primary" type="submit">Prepare the changes</button></div>`);
    form.dataset.kind = kind;
  };
  view.querySelectorAll("[data-kind]").forEach((b) => b.addEventListener("click", () => {
    view.querySelectorAll("[data-kind]").forEach((o) => o.setAttribute("aria-pressed", String(o === b))); draw(b.dataset.kind); result.innerHTML = "";
  }));
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    const data = Object.fromEntries(new FormData(form));
    showProposal(result, api(`/api/disruptions/${form.dataset.kind}`, data));
  });
  draw("rain");
  document.getElementById("weather").addEventListener("click", async (e) => {
    const box = document.getElementById("forecast"); e.target.disabled = true;
    box.innerHTML = `<p class="soft">Asking Open-Meteo…</p>`;
    try {
      const w = await api("/api/weather");
      const risky = w.windows.filter((x) => x.matches);
      box.innerHTML = `<section class="panel" style="margin-bottom:20px"><h2>Rain forecast</h2>${w.windows.length ? `<table class="list"><tbody>${w.windows.map((x) =>
        `<tr><td>${esc(day(x.day))}</td><td class="n">${x.start} to ${x.end}</td><td>up to ${x.peak}% chance</td><td>${x.matches} outdoor matches</td>
         <td>${x.matches ? `<button class="small-button" data-rain='${JSON.stringify(x)}'>Prepare a rain plan</button>` : ""}</td></tr>`).join("")}</tbody></table>`
        : `<p class="ok">No rain above ${w.threshold}% chance in the next three days.</p>`}
        ${risky.length ? "" : ""}<div id="rainplan"></div></section>`;
      box.querySelectorAll("[data-rain]").forEach((b) => b.addEventListener("click", () => {
        const x = JSON.parse(b.dataset.rain);
        showProposal(document.getElementById("rainplan"), api("/api/disruptions/rain", { day: x.day, start: x.start, end: x.end }));
      }));
    } catch (error) { fail(box, error); }
    e.target.disabled = false;
  });
}

/* ------------------------------------------------------------------- Events */

async function showEvents() {
  view.innerHTML = `<div class="head"><h1>Events</h1></div><div class="side"><section class="panel" id="list"></section>
    <section class="panel stack"><h2>New event</h2><form id="new" class="stack">
      <label>Name<input name="name" required maxlength="80" placeholder="Spring Ladder"></label>
      <div class="fields"><label>Format<select name="format">${Object.entries(FORMAT).map(([k, t]) => `<option value="${k}">${t}</option>`).join("")}</select></label>
        <label>Groups<input name="groups" type="number" min="1" max="8" value="1"></label></div>
      <div class="fields"><label>First day<input type="date" name="start_date" value="${addDays(info.today, 1)}" required></label>
        <label>Last day<input type="date" name="end_date" value="${addDays(info.today, 21)}" required></label></div>
      <div class="fields"><label>Match minutes<input name="match_minutes" type="number" min="30" max="240" step="15" value="90"></label>
        <label>Rest minutes<input name="rest_minutes" type="number" min="0" max="600" step="15" value="60"></label>
        <label>Matches a day<input name="per_day" type="number" min="1" max="4" value="1"></label></div>
      <div class="fields"><label>Lowest rating<input id="low" type="number" value="0"></label><label>Highest rating<input id="high" type="number" value="3000"></label></div>
      <fieldset class="panel" style="padding:10px;max-height:230px;overflow:auto"><legend class="soft small">Players <span id="chosen"></span></legend><div id="who"></div></fieldset>
      <button class="primary" type="submit">Make the draw and schedule</button></form><div id="made"></div></section></div>`;
  const list = document.getElementById("list");
  list.innerHTML = info.events.length ? `<table class="list"><thead><tr><th>Event</th><th>Format</th><th>Dates</th></tr></thead><tbody>${info.events.map((e) =>
    `<tr><td><a href="#event/${e.id}"><b>${esc(e.name)}</b></a></td><td>${FORMAT[e.format]}</td><td class="n">${esc(shortDay(e.start_date))} to ${esc(shortDay(e.end_date))}</td></tr>`).join("")}</tbody></table>`
    : `<p>No events yet. Make the first one with the form.</p>`;
  const people = (await api("/api/players")).filter((p) => p.active);
  const who = document.getElementById("who"), low = document.getElementById("low"), high = document.getElementById("high");
  const pick = () => {
    who.innerHTML = people.map((p) => `<label style="display:flex;gap:8px;align-items:center;color:var(--ink);font-size:14px">
      <input type="checkbox" name="player" value="${p.id}"${p.rating >= +low.value && p.rating <= +high.value ? " checked" : ""}>${esc(p.name)} <span class="soft">${p.rating}</span></label>`).join("");
    count();
  };
  const count = () => { document.getElementById("chosen").textContent = `(${who.querySelectorAll("input:checked").length} chosen)`; };
  low.addEventListener("change", pick); high.addEventListener("change", pick); who.addEventListener("change", count);
  pick();
  document.getElementById("new").addEventListener("submit", (e) => {
    e.preventDefault();
    const data = Object.fromEntries(new FormData(e.target));
    data.player_ids = [...who.querySelectorAll("input:checked")].map((x) => +x.value);
    const box = document.getElementById("made");
    showProposal(box, api("/api/events", data), () => showEvents());
  });
}

async function showEvent(id) {
  view.innerHTML = `<p class="soft message">Loading…</p>`;
  let data;
  try { data = await api(`/api/events/${id}`); } catch (error) { fail(view, error); return; }
  const e = data.event, ms = data.matches, real = ms.filter((m) => m.status !== "bye");
  const waiting = real.filter((m) => m.status === "scheduled" && !m.start && m.a && m.b);
  const tabs = [["schedule", "Schedule"], [e.format === "round_robin" ? "standings" : e.format === "ladder" ? "ladder" : "draw", e.format === "round_robin" ? "Standings" : e.format === "ladder" ? "Ladder" : "Draw"]];
  view.innerHTML = `<div class="head"><div><h1>${esc(e.name)}</h1><p class="soft">${FORMAT[e.format]}, ${esc(day(e.start_date))} to ${esc(day(e.end_date))}.
      ${real.filter((m) => m.status !== "scheduled").length} of ${real.length} matches finished.</p></div>
    <div class="actions">${waiting.length ? `<button id="place">Find times for ${waiting.length} waiting matches</button>` : ""}${e.format === "ladder" ? `<button id="round">Next ladder round</button>` : ""}</div></div>
    <div id="proposal"></div>
    <div class="tabs" role="group">${tabs.map(([k, t], i) => `<button data-tab="${k}" aria-pressed="${i === 0}">${t}</button>`).join("")}</div>
    <section class="panel" id="tab"></section>`;
  const tab = document.getElementById("tab");
  const draw = (name) => {
    if (name === "schedule") {
      tab.innerHTML = `<div class="scroll"><table class="list"><thead><tr><th>Match</th><th>Players</th><th>When</th><th>Court</th><th>Result</th><th></th></tr></thead><tbody>${real.map((m) => {
        const state = m.status === "scheduled" ? (m.start ? "" : "waiting") : m.status;
        return `<tr class="${m.status !== "scheduled" ? "done" : ""}"><td>${esc(m.label)}</td><td>${versus(m)}</td><td class="n">${esc(when(m.start))}</td><td>${esc(m.court || "")}</td>
          <td>${m.status === "scheduled" ? (state ? `<span class="status waiting">waiting</span>` : "") : `<span class="status ${m.status}">${esc(m.winner === m.a ? m.a_name : m.b_name)} won ${esc(m.score)}</span>`}</td>
          <td>${m.status === "scheduled" && m.a && m.b ? `<button class="small-button" data-match="${m.id}">Result or no show</button>` : ""}</td></tr>`;
      }).join("")}</tbody></table></div><div id="matchform"></div>`;
      tab.querySelectorAll("[data-match]").forEach((b) => b.addEventListener("click", () => matchForm(ms.find((m) => m.id === +b.dataset.match), id)));
    } else if (name === "standings") {
      const groups = [...new Set(data.standings.map((r) => r.group))];
      tab.innerHTML = groups.map((g) => `${g ? `<h3 style="margin:8px 0">Group ${esc(g)}</h3>` : ""}<table class="list"><thead><tr><th>Player</th><th>Played</th><th>Won</th><th>Lost</th><th>Sets</th></tr></thead><tbody>${
        data.standings.filter((r) => r.group === g).map((r) => `<tr><td>${esc(r.name)}</td><td class="n">${r.played}</td><td class="n"><b>${r.won}</b></td><td class="n">${r.lost}</td><td class="n">${r.sets_for} to ${r.sets_against}</td></tr>`).join("")}</tbody></table>`).join("");
    } else if (name === "ladder") {
      tab.innerHTML = `<table class="list"><thead><tr><th>Place</th><th>Player</th></tr></thead><tbody>${data.ladder.map((r) => `<tr><td class="n">${r.position}</td><td>${esc(r.name)}</td></tr>`).join("")}</tbody></table>`;
    } else {
      const rounds = [...new Set(ms.map((m) => m.round))];
      tab.innerHTML = `<div style="display:grid;grid-template-columns:repeat(${rounds.length},minmax(180px,1fr));gap:16px;overflow-x:auto">${rounds.map((r) =>
        `<div class="stack" style="align-content:space-around">${ms.filter((m) => m.round === r).map((m) => `<div class="panel" style="padding:10px">
          <div class="soft small">${esc(m.label)}</div><div${m.winner === m.a && m.a ? ' class="ok"' : ""}>${esc(m.a_name || (m.status === "bye" ? "" : "to be decided"))}</div>
          <div${m.winner === m.b && m.b ? ' class="ok"' : ""}>${esc(m.b_name || (m.status === "bye" ? "bye" : "to be decided"))}</div>
          <div class="soft small">${m.status === "bye" ? "" : m.status === "scheduled" ? esc(when(m.start)) : esc(m.score)}</div></div>`).join("")}</div>`).join("")}</div>`;
    }
  };
  view.querySelectorAll("[data-tab]").forEach((b) => b.addEventListener("click", () => {
    view.querySelectorAll("[data-tab]").forEach((o) => o.setAttribute("aria-pressed", String(o === b))); draw(b.dataset.tab);
  }));
  draw("schedule");
  const box = document.getElementById("proposal");
  const after = () => showEvent(id);
  document.getElementById("place")?.addEventListener("click", () => showProposal(box, api(`/api/events/${id}/place_waiting`, {}), after));
  document.getElementById("round")?.addEventListener("click", () => showProposal(box, api(`/api/events/${id}/ladder_round`, {}), after));
}

function matchForm(m, eventId) {
  const box = document.getElementById("matchform");
  box.innerHTML = `<section class="panel" style="margin-top:16px"><h3>${esc(m.label)}: ${versus(m)}</h3>
    <form id="score" class="fields" style="margin-top:10px"><label>Winner<select name="winner"><option value="${m.a}">${esc(m.a_name)}</option><option value="${m.b}">${esc(m.b_name)}</option></select></label>
      <label>Score, winner first<input name="score" placeholder="6-4 3-6 10-7" required></label><div class="actions" style="align-self:end"><button class="primary">Save result</button></div></form>
    <h3 style="margin-top:16px">Or a player did not come</h3>
    <form id="noshow" class="fields" style="margin-top:10px"><label>Who did not come<select name="absent"><option value="${m.a}">${esc(m.a_name)}</option><option value="${m.b}">${esc(m.b_name)}</option></select></label>
      <label>Then<select name="policy"><option value="walkover">Walkover to the opponent</option><option value="reschedule">Find a new time</option></select></label>
      <div class="actions" style="align-self:end"><button>Prepare</button></div></form><div id="ns"></div></section>`;
  box.scrollIntoView({ block: "nearest" });
  document.getElementById("score").addEventListener("submit", async (e) => {
    e.preventDefault();
    try { await api(`/api/matches/${m.id}/result`, Object.fromEntries(new FormData(e.target))); toast("Result saved."); await refreshCounts(); showEvent(eventId); }
    catch (error) { toast(error.message); }
  });
  document.getElementById("noshow").addEventListener("submit", (e) => {
    e.preventDefault();
    const ns = document.getElementById("ns");
    showProposal(ns, api(`/api/matches/${m.id}/no_show`, Object.fromEntries(new FormData(e.target))), () => showEvent(eventId));
  });
}

/* ---------------------------------------------------------------- Assistant */

const chat = [];
function showAssistant() {
  const services = info.services.filter((s) => s.ready);
  view.innerHTML = `<div class="head"><div><h1>Assistant</h1><p class="soft">Tell it what happened, in English, Urdu or Roman Urdu. It looks things up and prepares changes for you to check.</p></div>
      <label style="width:min(260px,100%)">AI service<select id="service">${services.map((s) => `<option value="${s.id}">${esc(s.title)}</option>`).join("")}<option value="offline">Offline, simple requests only</option></select></label></div>
    ${services.length ? "" : `<p class="panel note" style="margin-bottom:16px">No AI key yet, so only simple requests are understood. Add a free key under <a href="#settings">Settings</a>.</p>`}
    <div class="side"><section class="panel stack"><div class="chat" id="chat" aria-live="polite"></div>
      <form id="ask" class="actions"><textarea id="say" rows="2" placeholder="Court 3 is closed tomorrow morning for repairs" style="flex:1;min-width:0"></textarea><button class="primary">Send</button></form>
      <div class="examples">${["It will rain tomorrow from 2pm to 7pm", "Hina Malik is injured until next Sunday", "Who plays on Court 5 tomorrow?",
        "Make a knockout for players rated above 1500 next weekend", "Saturday ko barish hogi 4 se 8 baje tak"].map((t) => `<button data-example="${esc(t)}">${esc(t)}</button>`).join("")}</div></section>
    <div class="stack" id="made"></div></div>`;
  const box = document.getElementById("chat"), made = document.getElementById("made");
  const draw = () => {
    box.innerHTML = chat.map((m) => `<div class="bubble${m.role === "user" ? " me" : ""}">${text(m.content)}</div>`).join("") ||
      `<p class="soft">Ask about the schedule, or tell the assistant about rain, a closed court, an injury or a missed match.</p>`;
    box.scrollTop = box.scrollHeight;
  };
  draw();
  const send = async (words) => {
    if (!words.trim()) return;
    chat.push({ role: "user", content: words.trim() }); draw();
    const thinking = document.createElement("div"); thinking.className = "bubble soft"; thinking.textContent = "Thinking…"; box.append(thinking);
    try {
      const answer = await api("/api/assistant", { history: chat, service: document.getElementById("service").value });
      chat.push({ role: "assistant", content: answer.reply }); draw();
      for (const p of answer.proposals) made.insertAdjacentHTML("afterbegin", proposalCard(p));
      bindProposals(made);
      await refreshCounts();
    } catch (error) { thinking.remove(); chat.push({ role: "assistant", content: error.message }); draw(); }
  };
  document.getElementById("ask").addEventListener("submit", (e) => { e.preventDefault(); const t = document.getElementById("say"); send(t.value); t.value = ""; });
  document.getElementById("say").addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); document.getElementById("ask").requestSubmit(); } });
  view.querySelectorAll("[data-example]").forEach((b) => b.addEventListener("click", () => send(b.dataset.example)));
}

/* ------------------------------------------------------------------ Changes */

async function showChanges() {
  view.innerHTML = `<div class="head"><h1>Changes</h1><div class="tabs" role="group">${[["pending", "Waiting for you"], ["applied", "Applied"], ["discarded", "Discarded"]].map(([k, t], i) =>
    `<button data-status="${k}" aria-pressed="${i === 0}">${t}</button>`).join("")}</div></div><div class="stack" id="list"></div>`;
  const list = document.getElementById("list");
  const load = async (status) => {
    try {
      const items = await api(`/api/proposals?status=${status}`);
      list.innerHTML = items.map(proposalCard).join("") || `<p class="soft message">${status === "pending" ? "Nothing is waiting. Changes prepared on Today, Events or by the assistant appear here." : "None yet."}</p>`;
      bindProposals(list);
    } catch (error) { fail(list, error); }
  };
  view.querySelectorAll("[data-status]").forEach((b) => b.addEventListener("click", () => {
    view.querySelectorAll("[data-status]").forEach((o) => o.setAttribute("aria-pressed", String(o === b))); load(b.dataset.status);
  }));
  load("pending");
}

/* ------------------------------------------------------------------- Outbox */

async function showOutbox() {
  view.innerHTML = `<div class="head"><div><h1>Messages</h1><p class="soft">Open WhatsApp or e-mail with the message ready, send it, then mark it as sent.</p></div></div>
    <section class="panel" id="list"><p class="soft">Loading…</p></section>`;
  const list = document.getElementById("list");
  try {
    const items = await api("/api/messages?status=ready");
    list.innerHTML = items.length ? items.map((m) => `<div class="out" data-id="${m.id}"><div><b>${esc(m.player)}</b> <span class="soft small">${esc(m.phone || "no phone")} · ${esc(m.email || "no e-mail")}</span><p>${text(m.text)}</p></div>
      <div class="actions" style="align-content:start">${m.whatsapp ? `<a class="button small-button" target="_blank" rel="noopener" href="${esc(m.whatsapp)}" data-channel="whatsapp">WhatsApp</a>` : ""}
        ${m.mailto ? `<a class="button small-button" href="${esc(m.mailto)}" data-channel="email">E-mail app</a>` : ""}
        ${info.email && m.email ? `<button class="small-button" data-send>Send e-mail</button>` : ""}
        <button class="small-button" data-sent>Mark as sent</button><button class="small-button danger" data-dismiss>Remove</button></div></div>`).join("")
      : `<p class="soft">No messages waiting. Messages appear here when you apply a change.</p>`;
  } catch (error) { fail(list, error); return; }
  list.querySelectorAll(".out").forEach((row) => {
    const id = row.dataset.id, gone = async (action, data) => {
      try { await api(`/api/messages/${id}/${action}`, data || {}); row.remove(); await refreshCounts(); } catch (error) { toast(error.message); }
    };
    row.querySelectorAll("[data-channel]").forEach((a) => a.addEventListener("click", () => { row.dataset.channel = a.dataset.channel; }));
    row.querySelector("[data-sent]").addEventListener("click", () => gone("sent", { channel: row.dataset.channel || "" }));
    row.querySelector("[data-dismiss]").addEventListener("click", () => gone("dismiss"));
    row.querySelector("[data-send]")?.addEventListener("click", () => gone("email").then(() => toast("E-mail sent.")));
  });
}

/* ------------------------------------------------------------------ Players */

async function showPlayers(edit) {
  let people;
  try { people = await api("/api/players"); } catch (error) { fail(view, error); return; }
  const p = people.find((x) => x.id === +edit) || { name: "", rating: 1200, phone: "", email: "", language: "en", availability: {}, active: 1 };
  const avail = p.availability || {};
  view.innerHTML = `<div class="head"><h1>Players</h1><a class="button" href="#players/new">Add a player</a></div>
    <div class="side"><section class="panel scroll"><table class="list"><thead><tr><th>Name</th><th>Rating</th><th>Contact</th><th>Free</th></tr></thead><tbody>${people.map((x) =>
      `<tr class="${x.active ? "" : "done"}"><td><a href="#players/${x.id}">${esc(x.name)}</a>${x.active ? "" : " (inactive)"}</td><td class="n">${x.rating}</td>
       <td class="small">${esc(x.phone || "")}${x.phone && x.email ? "<br>" : ""}${esc(x.email || "")}</td>
       <td class="small soft">${Object.keys(x.availability).length ? Object.keys(x.availability).map((d) => d[0].toUpperCase() + d.slice(1)).join(" ") : "any time"}</td></tr>`).join("")}</tbody></table></section>
    <section class="panel"><h2>${p.id ? `Edit ${esc(p.name)}` : "New player"}</h2><form id="player" class="stack" style="margin-top:12px">
      <label>Name<input name="name" value="${esc(p.name)}" required></label>
      <div class="fields"><label>Rating<input name="rating" type="number" value="${p.rating}"></label><label>Messages in<select name="language"><option value="en">English</option><option value="ur"${p.language === "ur" ? " selected" : ""}>Urdu</option></select></label></div>
      <div class="fields"><label>Mobile for WhatsApp<input name="phone" value="${esc(p.phone)}" placeholder="03001234567"></label><label>E-mail<input name="email" type="email" value="${esc(p.email)}"></label></div>
      <div><span class="soft small">Free to play. Leave every day empty for any time.</span>${WEEK.map(([k, t]) => {
        const [a, b] = (avail[k] || [[]])[0] || [];
        return `<div class="avail" style="margin-top:6px"><span>${t}</span><input type="time" data-from="${k}" value="${a || ""}" aria-label="${t} from"><input type="time" data-to="${k}" value="${b || ""}" aria-label="${t} to">
          <button type="button" class="small-button" data-clear="${k}" aria-label="Clear ${t}">×</button></div>`;
      }).join("")}</div>
      <label style="display:flex;gap:8px;align-items:center;color:var(--ink)"><input type="checkbox" name="active"${p.active ? " checked" : ""}>Active member</label>
      <div class="actions"><button class="primary">Save</button></div></form></section></div>`;
  const form = document.getElementById("player");
  form.querySelectorAll("[data-clear]").forEach((b) => b.addEventListener("click", () => { form.querySelector(`[data-from=${b.dataset.clear}]`).value = ""; form.querySelector(`[data-to=${b.dataset.clear}]`).value = ""; }));
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const data = Object.fromEntries(new FormData(form));
    data.active = form.active.checked; data.id = p.id; data.availability = {};
    for (const [k] of WEEK) {
      const a = form.querySelector(`[data-from=${k}]`).value, b = form.querySelector(`[data-to=${k}]`).value;
      if (a && b) data.availability[k] = [[a, b]];
    }
    try { const saved = await api("/api/players", data); toast("Saved."); location.hash = `#players/${saved.id}`; } catch (error) { toast(error.message); }
  });
}

/* ----------------------------------------------------------------- Settings */

function showSettings() {
  const c = info.club;
  view.innerHTML = `<div class="head"><h1>Settings</h1></div><div class="grid">
    <section class="panel stack"><h2>Club</h2><form id="club-form" class="stack">
      <label>Club name<input name="club_name" value="${esc(c.club_name)}"></label>
      <div class="fields"><label>Opens<input type="time" name="open" value="${esc(c.open)}"></label><label>Closes<input type="time" name="close" value="${esc(c.close)}"></label></div>
      <div class="fields"><label>Latitude<input name="latitude" value="${esc(c.latitude)}"></label><label>Longitude<input name="longitude" value="${esc(c.longitude)}"></label>
        <label>Rain chance that counts, %<input name="rain_threshold" type="number" min="10" max="100" value="${esc(c.rain_threshold)}"></label></div>
      <p class="soft small">The location is used only for the rain forecast. The default is Lahore.</p>
      <button class="primary">Save club</button></form>
      <h2 style="margin-top:12px">Courts</h2><form id="courts" class="stack">${info.courts.map((x) => `<div class="actions"><input data-court="${x.id}" value="${esc(x.name)}" style="max-width:180px">
        <label style="display:flex;gap:6px;align-items:center;color:var(--ink)"><input type="checkbox" data-indoor="${x.id}"${x.indoor ? " checked" : ""}>Indoor</label></div>`).join("")}
      <button>Save courts</button></form></section>
    <div class="stack">${info.services.map((s) => `<section class="panel stack"><h2>${esc(s.title)}</h2><p class="${s.ready ? "ok" : "soft"}">${s.ready ? "A key is saved." : "No key saved yet."}</p>
      <p class="soft small">Free key at <a href="${s.link}" target="_blank" rel="noopener">${s.link.replace("https://", "")}</a>. It is stored only in this project's .env file. Never paste keys into a chat.</p>
      <label>New key<input type="password" data-key="${s.id}" autocomplete="off"></label>
      <div class="actions"><button class="primary" data-save="${s.id}">Save key</button><button data-test="${s.id}"${s.ready ? "" : " disabled"}>Test key</button>${s.ready ? `<button class="danger" data-remove="${s.id}">Remove key</button>` : ""}<span data-say="${s.id}"></span></div></section>`).join("")}
      <section class="panel stack"><h2>E-mail sending</h2><p class="soft small">Optional. With Gmail, turn on two step verification and create an app password. Without this, the Messages page opens your e-mail app instead.</p>
        <form id="smtp" class="fields"><label>Server<input name="SMTP_HOST" placeholder="smtp.gmail.com"></label><label>Port<input name="SMTP_PORT" value="587"></label>
          <label>Account<input name="SMTP_USER" placeholder="club@gmail.com"></label><label>App password<input name="SMTP_PASSWORD" type="password"></label>
          <div class="actions" style="align-self:end"><button>Save e-mail</button></div></form><p class="${info.email ? "ok" : "soft"} small">${info.email ? "E-mail sending is set up." : "Not set up."}</p></section>
      <section class="panel"><h2>Scheduler</h2><p>${esc(info.solver)}${info.solver.startsWith("greedy") ? `. OR-Tools could not be loaded on this computer, so a simpler scheduler with the same rules is used.` : "."}</p></section></div></div>`;
  const save = async (data, note) => { try { await api("/api/settings", data); await refreshCounts(); toast(note); showSettings(); } catch (error) { toast(error.message); } };
  document.getElementById("club-form").addEventListener("submit", (e) => { e.preventDefault(); save(Object.fromEntries(new FormData(e.target)), "Club saved."); });
  document.getElementById("smtp").addEventListener("submit", (e) => { e.preventDefault(); save(Object.fromEntries(new FormData(e.target)), "E-mail saved."); });
  document.getElementById("courts").addEventListener("submit", async (e) => {
    e.preventDefault();
    const courts = info.courts.map((x) => ({ id: x.id, name: view.querySelector(`[data-court="${x.id}"]`).value, indoor: view.querySelector(`[data-indoor="${x.id}"]`).checked }));
    try { await api("/api/courts", { courts }); await refreshCounts(); toast("Courts saved."); } catch (error) { toast(error.message); }
  });
  view.querySelectorAll("[data-save]").forEach((b) => b.addEventListener("click", () => {
    const value = view.querySelector(`[data-key="${b.dataset.save}"]`).value.trim();
    if (!value) { toast("Paste a key first."); return; }
    save({ [b.dataset.save]: value }, "Key saved.");
  }));
  view.querySelectorAll("[data-remove]").forEach((b) => b.addEventListener("click", () => save({ [b.dataset.remove]: "" }, "Key removed.")));
  view.querySelectorAll("[data-test]").forEach((b) => b.addEventListener("click", async () => {
    const say = view.querySelector(`[data-say="${b.dataset.test}"]`); b.disabled = true; say.textContent = "Testing…";
    try { const r = await api("/api/keys/test", { service: b.dataset.test }); say.innerHTML = `<span class="ok">The key works with ${esc(r.model)}.</span>`; }
    catch (error) { say.innerHTML = `<span class="error">${esc(error.message)}</span>`; }
    b.disabled = false;
  }));
}

/* -------------------------------------------------------------------- Start */

async function route() {
  const [page, arg] = location.hash.slice(1).split("/");
  const name = page || "today";
  document.querySelectorAll(".top nav a").forEach((a) => a.hash === `#${name === "event" ? "events" : name}` ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current"));
  try { await refreshCounts(); } catch (error) { fail(view, error); return; }
  const pages = { today: showToday, events: showEvents, event: () => showEvent(arg), assistant: showAssistant, changes: showChanges,
    outbox: showOutbox, players: () => showPlayers(arg), settings: showSettings };
  (pages[name] || showToday)();
  scrollTo(0, 0);
}
addEventListener("hashchange", route);
route();
