const MIC_TAIL_MS = 450;
const INTERRUPT_LIMIT = 0.5;
const LEAD_IN = 0.06;

const els = {
  title: document.getElementById("title"),
  meta: document.getElementById("meta"),
  start: document.getElementById("start"),
  stop: document.getElementById("stop"),
  interrupt: document.getElementById("interrupt"),
  state: document.getElementById("state"),
  review: document.getElementById("review"),
  level: document.getElementById("level"),
  micStatus: document.getElementById("micStatus"),
  notice: document.getElementById("notice"),
  log: document.getElementById("log"),
  latency: document.getElementById("latency"),
};

const STATE_LABELS = {
  idle: "Idle",
  listening: "Listening",
  hearing: "Hearing you",
  transcribing: "Transcribing",
  review: "Review your answer",
  thinking: "Thinking",
  speaking: "Speaking",
  paused: "Paused: speak now",
  ended: "Ended",
};

let session = null;
let draftEl = null;

function wordTimings(text, start, duration) {
  const words = text.split(/\s+/).filter(Boolean);
  const weights = words.map(
    (w) => w.length + 1 + (/[.!?]$/.test(w) ? 4 : /[,;:]$/.test(w) ? 2 : 0)
  );
  const total = weights.reduce((a, b) => a + b, 0) || 1;
  const span = Math.max(0, duration - LEAD_IN);
  let acc = 0;
  return words.map((word, i) => {
    const t0 = start + LEAD_IN + span * (acc / total);
    acc += weights[i];
    return { text: word, t0 };
  });
}

class Player {
  constructor(ctx, onIdle) {
    this.ctx = ctx;
    this.onIdle = onIdle;
    this.epoch = 0;
    this.chain = Promise.resolve();
    this.nextTime = 0;
    this.sources = new Set();
    this.pending = 0;
    this.wasActive = false;
  }

  enqueue(buffer, item) {
    const epoch = this.epoch;
    this.pending += 1;
    this.wasActive = true;
    this.chain = this.chain.then(async () => {
      try {
        const decoded = await this.ctx.decodeAudioData(buffer);
        if (epoch === this.epoch) this.schedule(decoded, item);
      } catch (err) {
        console.debug("decode failed", err);
        if (item) item.instant = true;
      } finally {
        this.pending -= 1;
        this.checkIdle();
      }
    });
  }

  schedule(decoded, item) {
    const source = this.ctx.createBufferSource();
    source.buffer = decoded;
    source.connect(this.ctx.destination);
    const start = Math.max(this.ctx.currentTime + 0.02, this.nextTime);
    source.start(start);
    this.nextTime = start + decoded.duration;
    if (item) item.words = wordTimings(item.text, start, decoded.duration);
    this.sources.add(source);
    source.onended = () => {
      this.sources.delete(source);
      this.checkIdle();
    };
  }

  flush() {
    this.epoch += 1;
    for (const source of this.sources) {
      try {
        source.stop();
      } catch (err) {
        console.debug(err);
      }
    }
    this.sources.clear();
    this.nextTime = 0;
    this.checkIdle();
  }

  pause() {
    this.ctx.suspend().catch(() => {});
  }

  resume() {
    this.ctx.resume().catch(() => {});
  }

  checkIdle() {
    if (this.wasActive && this.pending === 0 && this.sources.size === 0) {
      this.wasActive = false;
      if (this.onIdle) this.onIdle();
    }
  }

  get active() {
    return (
      this.pending > 0 ||
      this.sources.size > 0 ||
      this.ctx.currentTime < this.nextTime
    );
  }
}

class AgentTurn {
  constructor(id) {
    this.id = id;
    this.items = [];
    this.complete = false;
    this.interrupted = false;
    this.line = null;
    this.body = null;
    this.shown = "";
  }

  add(text, audio) {
    const item = { text, instant: !audio, words: null };
    this.items.push(item);
    return item;
  }

  total() {
    return this.items.reduce((n, item) => n + item.text.length, 0);
  }

  reveal(now) {
    const parts = [];
    for (const item of this.items) {
      if (item.instant) {
        parts.push(item.text);
        continue;
      }
      if (!item.words) break;
      const shown = [];
      for (const word of item.words) {
        if (word.t0 <= now) shown.push(word.text);
        else break;
      }
      if (shown.length) parts.push(shown.join(" "));
      if (shown.length < item.words.length) break;
    }
    const text = parts.join(" ");
    return { text, chars: text.length };
  }

  progress(now) {
    if (this.interrupted) return 1;
    const total = this.total();
    if (!total) return 0;
    return Math.min(1, this.reveal(now).chars / total);
  }

  render(now) {
    if (this.interrupted) return;
    const { text } = this.reveal(now);
    if (!text || text === this.shown) return;
    if (!this.line) {
      const made = makeLine("agent", "Interviewer");
      this.line = made.line;
      this.body = made.body;
      place(this.line);
    }
    this.body.textContent = text;
    this.shown = text;
    els.log.scrollTop = els.log.scrollHeight;
  }

  markInterrupted() {
    this.interrupted = true;
    if (this.line) this.line.classList.add("interrupted");
  }
}

function makeLine(kind, label) {
  const line = document.createElement("div");
  line.className = "line " + kind;
  const who = document.createElement("span");
  who.className = "who";
  who.textContent = label;
  const body = document.createElement("span");
  body.className = "body";
  line.append(who, body);
  return { line, who, body };
}

function place(node) {
  if (draftEl) els.log.insertBefore(node, draftEl.root);
  else els.log.append(node);
  els.log.scrollTop = els.log.scrollHeight;
}

function addCandidate(event) {
  let label = "You";
  let kind = "candidate";
  if (event.ignored) {
    label = "You (ignored)";
    kind += " ignored";
  } else if (event.added) {
    label = "You (added)";
  }
  const made = makeLine(kind, label);
  made.body.textContent = event.text;
  place(made.line);
}

function buildDraft() {
  const root = document.createElement("div");
  root.className = "draft";
  const made = makeLine("candidate", "You");
  const actions = document.createElement("div");
  actions.className = "draft-actions";
  const ok = document.createElement("button");
  ok.type = "button";
  ok.className = "ok";
  ok.textContent = "OK";
  const retry = document.createElement("button");
  retry.type = "button";
  retry.className = "retry";
  retry.textContent = "Retry";
  actions.append(ok, retry);
  root.append(made.line, actions);
  ok.addEventListener("click", onOk);
  retry.addEventListener("click", onRetry);
  return { root, who: made.who, body: made.body, ok, retry };
}

function showDraft(text, interjection) {
  if (!draftEl) {
    draftEl = buildDraft();
    els.log.append(draftEl.root);
  }
  draftEl.root.classList.remove("pending");
  draftEl.who.textContent = interjection ? "You (adding)" : "You";
  draftEl.body.textContent = text;
  draftEl.ok.disabled = false;
  draftEl.retry.disabled = false;
  els.log.scrollTop = els.log.scrollHeight;
}

function setDraftPending() {
  if (!draftEl) return;
  draftEl.root.classList.add("pending");
  draftEl.ok.disabled = true;
  draftEl.retry.disabled = true;
}

function clearDraft() {
  if (draftEl) {
    draftEl.root.remove();
    draftEl = null;
  }
}

function onOk() {
  if (!session || !draftEl || draftEl.ok.disabled) return;
  draftEl.ok.disabled = true;
  draftEl.retry.disabled = true;
  session.ws.send(JSON.stringify({ type: "confirm" }));
}

function onRetry() {
  if (!session || !draftEl) return;
  session.ws.send(JSON.stringify({ type: "retry" }));
  clearDraft();
}

function setPill(name) {
  if (els.state.dataset.state === name) return;
  els.state.dataset.state = name;
  els.state.textContent = STATE_LABELS[name] || name;
}

function renderState() {
  let name = session.serverState;
  if (session.ended) name = "ended";
  else if (session.interjecting) name = session.hearing ? "hearing" : "paused";
  else if (session.hearing) name = "hearing";
  else if (name === "listening" && session.player.active) name = "speaking";
  setPill(name);
}

function setNotice(text) {
  els.notice.textContent = text || "";
}

function setLevel(value) {
  els.level.style.width = Math.min(100, value * 400) + "%";
}

function showLatency() {
  if (!session || session.ttfa.length === 0) return;
  const values = session.ttfa;
  const avg = Math.round(values.reduce((a, b) => a + b, 0) / values.length);
  const last = values[values.length - 1];
  els.latency.textContent = "Server response time: last " + last + " ms, avg " + avg + " ms";
}

function micIsOpen() {
  if (!session || session.ended) return false;
  if (session.interjecting) return true;
  if (session.serverState === "thinking") return false;
  if (session.player.active) return false;
  return performance.now() >= session.micOpenAt;
}

function updateControls(now) {
  const turn = session.currentTurn;
  let allowed = false;
  if (
    turn &&
    !turn.interrupted &&
    !session.ended &&
    !session.interjecting &&
    session.player.active
  ) {
    allowed = turn.progress(now) < INTERRUPT_LIMIT;
  }
  els.interrupt.disabled = !(allowed || session.interjecting);
  els.interrupt.textContent = session.interjecting ? "Resume interviewer" : "Interrupt";
  if (session.ended) els.micStatus.textContent = "Mic off";
  else if (session.interjecting) els.micStatus.textContent = "Mic on: say what you want to add";
  else if (micIsOpen()) els.micStatus.textContent = "Mic on";
  else els.micStatus.textContent = "Mic paused while the interviewer speaks";
  renderState();
}

function tick() {
  if (session) {
    const now = session.playCtx.currentTime;
    for (const turn of session.turns.values()) turn.render(now);
    updateControls(now);
  }
  requestAnimationFrame(tick);
}

function onPlayerIdle() {
  if (!session) return;
  session.micOpenAt = performance.now() + MIC_TAIL_MS;
  if (session.ws.readyState === WebSocket.OPEN) {
    session.ws.send(JSON.stringify({ type: "playback_idle", count: session.audioCount }));
  }
}

function onInterruptClick() {
  if (!session || session.ended) return;
  if (session.interjecting) {
    session.ws.send(JSON.stringify({ type: "interrupt_cancel" }));
    session.interjecting = false;
    clearDraft();
    session.player.resume();
    return;
  }
  const turn = session.currentTurn;
  if (!turn || turn.interrupted) return;
  const progress = turn.progress(session.playCtx.currentTime);
  if (progress >= INTERRUPT_LIMIT) return;
  session.interjecting = true;
  session.hearing = false;
  session.player.pause();
  session.ws.send(JSON.stringify({ type: "interrupt", progress }));
}

function onEvent(event) {
  switch (event.type) {
    case "ready":
      els.title.textContent = event.title;
      els.meta.textContent = event.role + " at " + event.company + " with " + event.interviewer + " (AI)";
      break;
    case "state":
      session.serverState = event.state;
      session.hearing = false;
      break;
    case "user_speaking":
      session.hearing = true;
      break;
    case "draft":
      showDraft(event.text, event.interjection);
      break;
    case "draft_pending":
      setDraftPending();
      break;
    case "draft_cleared":
      clearDraft();
      break;
    case "transcript":
      clearDraft();
      addCandidate(event);
      break;
    case "agent_text": {
      let turn = session.turns.get(event.turn);
      if (!turn) {
        turn = new AgentTurn(event.turn);
        session.turns.set(event.turn, turn);
        session.currentTurn = turn;
      }
      const item = turn.add(event.text, event.audio);
      if (event.audio) session.awaiting.push(item);
      break;
    }
    case "agent_turn_end": {
      const turn = session.turns.get(event.turn);
      if (turn) turn.complete = true;
      break;
    }
    case "interject":
      break;
    case "interject_end":
      session.interjecting = false;
      clearDraft();
      if (event.result === "resume" || event.result === "denied") {
        session.player.resume();
      } else {
        if (session.currentTurn) session.currentTurn.markInterrupted();
        session.awaiting.length = 0;
        session.player.flush();
        session.player.resume();
      }
      break;
    case "metrics":
      session.ttfa.push(event.ttfa_ms);
      showLatency();
      break;
    case "error":
      setNotice(event.message);
      break;
    case "ended":
      session.ended = true;
      session.interjecting = false;
      clearDraft();
      session.stream.getTracks().forEach((t) => t.stop());
      setNotice(
        event.report
          ? "Interview finished. Report saved in reports/" + event.report
          : "Interview finished."
      );
      finishWhenDrained();
      break;
    default:
      break;
  }
}

function onMessage(data) {
  if (!session) return;
  if (typeof data === "string") {
    try {
      onEvent(JSON.parse(data));
    } catch (err) {
      console.debug("bad event", err);
    }
    return;
  }
  session.audioCount += 1;
  session.player.enqueue(data, session.awaiting.shift());
}

function finishWhenDrained() {
  const current = session;
  if (!current) return;
  const tick = () => {
    if (session !== current) return;
    if (current.player.active) {
      setTimeout(tick, 200);
      return;
    }
    current.ws.close();
    teardown(true);
  };
  tick();
}

function teardown(keepNotice) {
  const current = session;
  session = null;
  if (current) {
    try {
      current.stream.getTracks().forEach((t) => t.stop());
      current.node.disconnect();
      current.micCtx.close();
      current.playCtx.close();
    } catch (err) {
      console.debug(err);
    }
  }
  clearDraft();
  els.start.disabled = false;
  els.stop.disabled = true;
  els.interrupt.disabled = true;
  els.interrupt.textContent = "Interrupt";
  els.review.disabled = false;
  els.micStatus.textContent = "Mic off";
  setLevel(0);
  if (!keepNotice) setNotice("");
  setPill(current && current.ended ? "ended" : "idle");
}

async function start() {
  els.start.disabled = true;
  els.review.disabled = true;
  els.log.replaceChildren();
  draftEl = null;
  els.latency.textContent = "";
  setNotice("");

  let stream = null;
  let micCtx = null;
  let playCtx = null;
  try {
    playCtx = new AudioContext();
    await playCtx.resume();

    stream = await navigator.mediaDevices.getUserMedia({
      audio: {
        channelCount: 1,
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true,
      },
    });

    try {
      micCtx = new AudioContext({ sampleRate: 16000 });
    } catch (err) {
      micCtx = new AudioContext();
    }
    await micCtx.resume();
    await micCtx.audioWorklet.addModule("/worklet.js");

    const source = micCtx.createMediaStreamSource(stream);
    const node = new AudioWorkletNode(micCtx, "pcm-capture");
    const mute = micCtx.createGain();
    mute.gain.value = 0;
    source.connect(node);
    node.connect(mute);
    mute.connect(micCtx.destination);

    const scheme = location.protocol === "https:" ? "wss" : "ws";
    const ws = new WebSocket(scheme + "://" + location.host + "/ws");
    ws.binaryType = "arraybuffer";

    session = {
      ws,
      stream,
      micCtx,
      playCtx,
      node,
      player: new Player(playCtx, onPlayerIdle),
      turns: new Map(),
      currentTurn: null,
      awaiting: [],
      ttfa: [],
      ended: false,
      audioCount: 0,
      serverState: "idle",
      hearing: false,
      interjecting: false,
      micOpenAt: 0,
    };

    node.port.onmessage = (message) => {
      const data = message.data;
      if (data.type === "pcm") {
        if (micIsOpen() && ws.readyState === WebSocket.OPEN) ws.send(data.buffer);
      } else if (data.type === "level") {
        setLevel(micIsOpen() ? data.value : 0);
      }
    };

    ws.onopen = () =>
      ws.send(
        JSON.stringify({
          type: "start",
          playback_ack: true,
          review: els.review.checked,
        })
      );
    ws.onmessage = (message) => onMessage(message.data);
    ws.onerror = () => setNotice("Connection error. Is the server running?");
    ws.onclose = () => {
      if (session && !session.ended) {
        setNotice("Connection closed.");
        teardown(true);
      }
    };

    els.stop.disabled = false;
    session.serverState = "listening";
  } catch (err) {
    if (stream) stream.getTracks().forEach((t) => t.stop());
    if (micCtx) micCtx.close();
    if (playCtx) playCtx.close();
    session = null;
    els.start.disabled = false;
    els.review.disabled = false;
    setNotice(
      err && err.name === "NotAllowedError"
        ? "Microphone access was denied."
        : "Could not start: " + (err && err.message ? err.message : err)
    );
  }
}

function stop() {
  if (!session) return;
  const current = session;
  try {
    current.ws.send(JSON.stringify({ type: "stop" }));
    current.ws.close();
  } catch (err) {
    console.debug(err);
  }
  teardown(false);
}

els.start.addEventListener("click", start);
els.stop.addEventListener("click", stop);
els.interrupt.addEventListener("click", onInterruptClick);
requestAnimationFrame(tick);

fetch("/api/interview")
  .then((response) => response.json())
  .then((info) => {
    els.title.textContent = info.title;
    els.meta.textContent = info.role + " at " + info.company;
  })
  .catch(() => {});
