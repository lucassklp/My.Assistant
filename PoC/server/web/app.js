// PWA da Minnie: mais um cliente do /ws (como o Pi), com botão de falar no lugar da wake word.
// Os textos da interface vêm de i18n.js, no idioma da Minnie (muda quando alguém troca por voz ou pelo seletor).
import { Mic, Player } from "/audio.js";
import { getLang, locale, setLang, t } from "/i18n.js";

const $ = (id) => document.getElementById(id);
const MIC_STATES = ["idle", "listening", "playing"];

const player = new Player();
const mic = new Mic(player.ctx, (chunk) => {
  // half-duplex: só manda o mic enquanto ela ouve (o servidor também descarta fora disso)
  if (state === "listening" && ws?.readyState === WebSocket.OPEN) ws.send(chunk);
});

let ws = null;
let state = "idle";
let micWanted = false; // a conversa começou pelo botão: o mic fica aberto até ela voltar a idle
let audioKind = null; // o que está tocando: "voice" | "music" | "alarm"
let partialEl = null;
let info = { timezone: undefined, push_key: null, https_port: 0 };
let volume = clampVolume(Number(localStorage.getItem("volume") ?? 70));
let reconnectDelay = 1000;
let reconnectTimer = null;
let lastAlarms = [];
let pushMsg = ["pushIdle", {}]; // [chave, valores] do texto das notificações, para retraduzir

function clampVolume(v) {
  return Math.max(0, Math.min(100, Math.round(Number.isFinite(v) ? v : 70)));
}

// --- WebSocket ----------------------------------------------------------------------
function send(obj) {
  if (ws?.readyState === WebSocket.OPEN) ws.send(JSON.stringify(obj));
}

function connect() {
  if (ws && ws.readyState !== WebSocket.CLOSED) return;
  clearTimeout(reconnectTimer);
  const proto = location.protocol === "https:" ? "wss" : "ws";
  ws = new WebSocket(`${proto}://${location.host}/ws`);
  ws.binaryType = "arraybuffer";
  ws.onopen = () => {
    reconnectDelay = 1000;
    $("conn").dataset.on = "true";
    renderConn();
    send({ type: "hello", sample_rate: player.sampleRate, channels: 1, volume, client: "web" });
  };
  ws.onclose = () => {
    $("conn").dataset.on = "false";
    renderConn();
    player.stop();
    setState("idle");
    reconnectTimer = setTimeout(connect, reconnectDelay);
    reconnectDelay = Math.min(reconnectDelay * 2, 8000);
  };
  ws.onmessage = (e) => {
    if (typeof e.data === "string") onMessage(JSON.parse(e.data));
    else player.feed(e.data);
  };
}

function onMessage(m) {
  switch (m.type) {
    case "state":
      setState(m.value);
      break;
    case "partial":
      showPartial(m.text);
      break;
    case "transcript":
      finishPartial(m.text);
      break;
    case "say":
      addBubble("minnie", m.text);
      break;
    case "play_sound":
      if (m.name === "confirm") player.playConfirm();
      break;
    case "audio_start":
      audioKind = m.kind || "voice";
      player.start(m.sample_rate, m.kind);
      updateControls();
      break;
    case "audio_end":
      break;
    case "duck":
      player.duck(m.value);
      break;
    case "stop_audio":
      player.stop();
      audioKind = null;
      updateControls();
      break;
    case "response_end":
      player.whenDrained(() => {
        send({ type: "playback_done" });
        audioKind = null;
        updateControls();
      });
      break;
    case "set_volume": {
      const v = clampVolume(m.value ?? volume + (m.delta || 0));
      applyVolume(v);
      send({ type: "volume", ok: true, value: v, backend: "web" });
      break;
    }
    case "alarms":
      renderAlarms(m.items);
      break;
    case "language":
      applyLanguage(m.value);
      break;
  }
}

// --- idioma --------------------------------------------------------------------------
function renderConn() {
  $("conn").textContent = t($("conn").dataset.on === "true" ? "connected" : "disconnected");
}

/** O idioma da Minnie mudou (voz, seletor ou outro aparelho): retraduz a interface. */
function applyLanguage(code) {
  setLang(code);
  $("lang").value = getLang();
  renderConn();
  renderStatus();
  updateControls();
  renderAlarms(lastAlarms);
  renderTimezone();
  showPushText(...pushMsg);
}

$("lang").addEventListener("change", async (e) => {
  const previous = getLang();
  const code = e.target.value;
  applyLanguage(code); // já troca aqui; o servidor confirma com {"type":"language"} para todos
  try {
    const r = await fetch("/api/language", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ language: code }),
    });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
  } catch (err) {
    console.warn("idioma:", err);
    applyLanguage(previous);
  }
});

// --- estado e botão de falar ---------------------------------------------------------
function setState(value) {
  state = value;
  $("talk").dataset.state = value;
  $("status").dataset.state = value;
  renderStatus();
  if (value === "idle") {
    micWanted = false;
    mic.stop();
    clearPartial();
  } else if (value === "listening" && micWanted && !mic.open) {
    openMic();
  }
  updateControls();
}

function renderStatus() {
  const key = state === "playing" && audioKind === "alarm" ? "status.alarm" : `status.${state}`;
  $("status").textContent = t(key);
}

function updateControls() {
  const busy = state === "thinking" || state === "speaking";
  $("talk").disabled = busy || ws?.readyState !== WebSocket.OPEN;
  $("talk-label").textContent = t(state === "listening" ? "talkListening" : "talk");
  $("stop").hidden = !(state === "playing" || (audioKind && audioKind !== "voice"));
  $("stop").textContent = t(audioKind === "alarm" ? "stopAlarm" : "stop");
  $("text").disabled = busy;
  if (state === "playing" && audioKind === "alarm") renderStatus();
}

async function openMic() {
  $("mic-error").hidden = true;
  try {
    await mic.start();
    return true;
  } catch (e) {
    micWanted = false;
    $("mic-error").textContent = e.name === "NotAllowedError" ? t("micDenied") : t("micError", { msg: e.message });
    $("mic-error").hidden = false;
    return false;
  }
}

$("talk").addEventListener("click", async () => {
  await unlockAudio();
  micWanted = true;
  if (!(await openMic())) return;
  send({ type: "listen" });
});

$("stop").addEventListener("click", () => {
  send({ type: "stop_music" });
  player.stop();
  audioKind = null;
  updateControls();
});

$("text-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const text = $("text").value.trim();
  if (!text) return;
  await unlockAudio();
  if (!MIC_STATES.includes(state)) return;
  send({ type: "text", text });
  $("text").value = "";
});

document.querySelector(".chips").addEventListener("click", async (e) => {
  const b = e.target.closest("button");
  if (!b) return;
  if (b.dataset.fill) {
    $("text").value = b.dataset.fill;
    $("text").focus();
    return;
  }
  await unlockAudio();
  if (MIC_STATES.includes(state)) send({ type: "text", text: b.dataset.say });
});

// --- conversa ------------------------------------------------------------------------
function addBubble(who, text) {
  const li = document.createElement("li");
  li.className = who;
  li.textContent = text;
  $("log").append(li);
  while ($("log").children.length > 60) $("log").firstElementChild.remove();
  li.scrollIntoView({ block: "nearest" });
  return li;
}

function showPartial(text) {
  if (!text) return;
  if (!partialEl) partialEl = addBubble("user partial", text);
  else partialEl.textContent = text;
}

function finishPartial(text) {
  if (text) {
    if (partialEl) {
      partialEl.textContent = text;
      partialEl.classList.remove("partial");
    } else {
      addBubble("user", text);
    }
  } else {
    partialEl?.remove();
  }
  partialEl = null;
}

function clearPartial() {
  partialEl?.remove();
  partialEl = null;
}

// --- som e volume --------------------------------------------------------------------
async function unlockAudio() {
  try {
    await player.resume();
  } catch { /* sem gesto ainda */ }
  $("unlock").hidden = player.running;
}

function applyVolume(v) {
  volume = v;
  localStorage.setItem("volume", String(v));
  player.setVolume(v);
  $("volume").value = String(v);
  $("volume-out").textContent = String(v);
}

$("volume").addEventListener("input", (e) => applyVolume(clampVolume(Number(e.target.value))));
$("volume").addEventListener("change", () => send({ type: "volume", ok: true, value: volume, backend: "web" }));
$("unlock").addEventListener("click", unlockAudio);
document.addEventListener("pointerdown", unlockAudio, { capture: true });

// --- alarmes -------------------------------------------------------------------------
function fmt(iso, opts) {
  return new Intl.DateTimeFormat(locale(), { timeZone: info.timezone, ...opts }).format(new Date(iso));
}

function renderAlarms(items) {
  lastAlarms = items;
  const ul = $("alarms");
  ul.replaceChildren();
  for (const a of items) {
    const li = document.createElement("li");
    const when = document.createElement("span");
    when.className = "when";
    when.textContent = fmt(a.at, { weekday: "short", day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
    when.title = a.spoken;
    const what = document.createElement("span");
    what.className = "what";
    what.textContent = a.label || t("alarmDefault");
    const del = document.createElement("button");
    del.type = "button";
    del.textContent = t("alarmCancel");
    del.setAttribute("aria-label", t("alarmCancelAria", { what: a.label || t("alarmDefault") }));
    del.addEventListener("click", async () => {
      del.disabled = true;
      await fetch(`/api/alarms/${encodeURIComponent(a.id)}`, { method: "DELETE" });
      loadAlarms();
    });
    li.append(when, what, del);
    ul.append(li);
  }
  $("no-alarms").hidden = items.length > 0;
}

async function loadAlarms() {
  try {
    renderAlarms(await (await fetch("/api/alarms")).json());
  } catch (e) {
    console.warn("alarmes:", e);
  }
}

/** "AAAA-MM-DDTHH:MM" de agora + min minutos, no fuso do servidor (para o datetime-local). */
function localInput(minutes) {
  const parts = Object.fromEntries(
    new Intl.DateTimeFormat("en-CA", {
      timeZone: info.timezone, year: "numeric", month: "2-digit", day: "2-digit",
      hour: "2-digit", minute: "2-digit", hourCycle: "h23",
    }).formatToParts(new Date(Date.now() + minutes * 60000)).map((p) => [p.type, p.value]),
  );
  return `${parts.year}-${parts.month}-${parts.day}T${parts.hour}:${parts.minute}`;
}

$("alarm-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  $("alarm-error").hidden = true;
  const r = await fetch("/api/alarms", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ when: $("alarm-when").value, label: $("alarm-label").value }),
  });
  if (!r.ok) {
    const err = await r.json().catch(() => ({}));
    $("alarm-error").textContent = (typeof err.detail === "string" && err.detail) || t("alarmCreateError");
    $("alarm-error").hidden = false;
    return;
  }
  $("alarm-label").value = "";
  $("alarm-when").value = localInput(60);
  loadAlarms();
});

// --- notificações (Web Push) ---------------------------------------------------------
function b64ToBytes(b64) {
  const s = atob((b64 + "=".repeat((4 - (b64.length % 4)) % 4)).replace(/-/g, "+").replace(/_/g, "/"));
  return Uint8Array.from(s, (c) => c.charCodeAt(0));
}

function sameKey(sub, key) {
  const cur = sub.options?.applicationServerKey;
  if (!cur) return true;
  const a = new Uint8Array(cur);
  const b = b64ToBytes(key);
  return a.length === b.length && a.every((x, i) => x === b[i]);
}

async function pushRegistration() {
  if (!("serviceWorker" in navigator) || !("PushManager" in window) || !window.isSecureContext) return null;
  return navigator.serviceWorker.ready;
}

async function saveSubscription(sub) {
  await fetch("/api/push/subscribe", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(sub.toJSON()),
  });
}

function showPushText(key, vars = {}) {
  pushMsg = [key, vars];
  $("push-status").textContent = t(key, vars);
}

function showPush(on, key) {
  showPushText(key);
  $("push-enable").hidden = on;
  $("push-test").hidden = !on;
}

async function refreshPush() {
  const reg = await pushRegistration();
  if (!reg) {
    const ios = /iPhone|iPad/.test(navigator.userAgent);
    showPush(false, ios && window.isSecureContext ? "pushIos" : "pushUnsupported");
    $("push-enable").hidden = true;
    return;
  }
  const sub = await reg.pushManager.getSubscription();
  if (sub && Notification.permission === "granted" && info.push_key && sameKey(sub, info.push_key)) {
    await saveSubscription(sub); // o servidor pode ter perdido a lista
    showPush(true, "pushOn");
  } else {
    showPush(false, Notification.permission === "denied" ? "pushDenied" : "pushIdle");
  }
}

$("push-enable").addEventListener("click", async () => {
  try {
    const perm = await Notification.requestPermission();
    if (perm !== "granted") return refreshPush();
    const reg = await pushRegistration();
    let sub = await reg.pushManager.getSubscription();
    if (sub && !sameKey(sub, info.push_key)) {
      await sub.unsubscribe();
      sub = null;
    }
    sub ||= await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: b64ToBytes(info.push_key) });
    await saveSubscription(sub);
  } catch (e) {
    showPushText("pushFailed", { msg: e.message });
    return;
  }
  refreshPush();
});

$("push-test").addEventListener("click", async () => {
  const r = await (await fetch("/api/push/test", { method: "POST" })).json();
  showPushText(r.sent ? "pushSent" : "pushNone");
});

// --- início --------------------------------------------------------------------------
function renderTimezone() {
  const tzBrowser = Intl.DateTimeFormat().resolvedOptions().timeZone;
  $("tz").textContent = info.timezone && info.timezone !== tzBrowser ? t("timezone", { tz: info.timezone }) : "";
}

async function init() {
  applyLanguage(getLang()); // o último idioma visto, até o servidor responder
  applyVolume(volume);
  $("unlock").hidden = player.running;
  try {
    info = await (await fetch("/api/info")).json();
    if (info.language) applyLanguage(info.language);
  } catch (e) {
    console.warn("info:", e);
  }
  renderTimezone();
  $("alarm-when").value = localInput(60);

  if (!window.isSecureContext) {
    const url = `https://${location.hostname}:${info.https_port}/`;
    $("https-link").href = url;
    $("https-link").textContent = url;
    $("insecure").hidden = !info.https_port;
  }
  if ("serviceWorker" in navigator && window.isSecureContext) {
    navigator.serviceWorker.register("/sw.js").catch((e) => console.warn("service worker:", e));
  }

  connect();
  loadAlarms();
  refreshPush();

  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState !== "visible") return;
    loadAlarms();
    connect();
  });
}

init();
