const els = {
  title: document.getElementById("title"),
  meta: document.getElementById("meta"),
  start: document.getElementById("start"),
  stop: document.getElementById("stop"),
  state: document.getElementById("state"),
  level: document.getElementById("level"),
  notice: document.getElementById("notice"),
  log: document.getElementById("log"),
  latency: document.getElementById("latency"),
};

const STATE_LABELS = {
  idle: "Idle",
  listening: "Listening",
  hearing: "Hearing you",
  thinking: "Thinking",
  speaking: "Speaking",
  ended: "Ended",
};

let session = null;
let lastSpeaker = null;
let lastBubble = null;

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

  enqueue(buffer) {
    const epoch = this.epoch;
    this.pending += 1;
    this.wasActive = true;
    this.chain = this.chain.then(async () => {
      try {
        const decoded = await this.ctx.decodeAudioData(buffer);
        if (epoch === this.epoch) this.schedule(decoded);
      } catch (err) {
        console.debug("decode failed", err);
      } finally {
        this.pending -= 1;
        this.checkIdle();
      }
    });
  }

  schedule(decoded) {
    const source = this.ctx.createBufferSource();
    source.buffer = decoded;
    source.connect(this.ctx.destination);
    const start = Math.max(this.ctx.currentTime + 0.02, this.nextTime);
    source.start(start);
    this.nextTime = start + decoded.duration;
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

  checkIdle() {
    if (this.wasActive && this.pending === 0 && this.sources.size === 0) {
      this.wasActive = false;
      if (this.onIdle) this.onIdle();
    }
  }

  get busy() {
    return this.ctx.currentTime < this.nextTime;
  }

  get active() {
    return this.busy || this.pending > 0;
  }
}

function setState(name) {
  els.state.dataset.state = name;
  els.state.textContent = STATE_LABELS[name] || name;
}

function setNotice(text) {
  els.notice.textContent = text || "";
}

function setLevel(value) {
  els.level.style.width = Math.min(100, value * 400) + "%";
}

function addLine(speaker, text) {
  if (speaker === lastSpeaker && lastBubble) {
    lastBubble.textContent += " " + text;
  } else {
    const line = document.createElement("div");
    line.className = "line " + speaker;
    const who = document.createElement("span");
    who.className = "who";
    who.textContent = speaker === "agent" ? "Interviewer" : "You";
    const body = document.createElement("span");
    body.textContent = text;
    line.append(who, body);
    els.log.append(line);
    lastBubble = body;
    lastSpeaker = speaker;
  }
  els.log.scrollTop = els.log.scrollHeight;
}

function showLatency() {
  if (!session || session.ttfa.length === 0) return;
  const values = session.ttfa;
  const avg = Math.round(values.reduce((a, b) => a + b, 0) / values.length);
  const last = values[values.length - 1];
  els.latency.textContent = "Server response time: last " + last + " ms, avg " + avg + " ms";
}

function onPlayerIdle() {
  if (!session) return;
  if (session.ws.readyState === WebSocket.OPEN) {
    session.ws.send(JSON.stringify({ type: "playback_idle", count: session.audioCount }));
  }
  if (session.serverState === "listening") setState("listening");
}

function onEvent(event) {
  switch (event.type) {
    case "ready":
      els.title.textContent = event.title;
      els.meta.textContent = event.role + " at " + event.company + " with " + event.interviewer + " (AI)";
      break;
    case "state":
      session.serverState = event.state;
      if (event.state === "listening" && session.player.active) {
        setState("speaking");
      } else {
        setState(event.state);
      }
      break;
    case "user_speaking":
      session.player.flush();
      setState("hearing");
      break;
    case "agent_text":
      addLine("agent", event.text);
      break;
    case "transcript":
      addLine("candidate", event.text);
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
      session.serverState = "ended";
      setState("ended");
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
  session.player.enqueue(data);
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
  els.start.disabled = false;
  els.stop.disabled = true;
  setLevel(0);
  if (!keepNotice) setNotice("");
  if (!current || !current.ended) setState("idle");
}

async function start() {
  els.start.disabled = true;
  els.log.replaceChildren();
  els.latency.textContent = "";
  lastSpeaker = null;
  lastBubble = null;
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
      ttfa: [],
      ended: false,
      audioCount: 0,
      serverState: "idle",
    };

    node.port.onmessage = (message) => {
      const data = message.data;
      if (data.type === "pcm") {
        if (ws.readyState === WebSocket.OPEN) ws.send(data.buffer);
      } else if (data.type === "level") {
        setLevel(data.value);
      }
    };

    ws.onopen = () => ws.send(JSON.stringify({ type: "start", playback_ack: true }));
    ws.onmessage = (message) => onMessage(message.data);
    ws.onerror = () => setNotice("Connection error. Is the server running?");
    ws.onclose = () => {
      if (session && !session.ended) {
        setNotice("Connection closed.");
        teardown(true);
      }
    };

    els.stop.disabled = false;
    setState("listening");
  } catch (err) {
    if (stream) stream.getTracks().forEach((t) => t.stop());
    if (micCtx) micCtx.close();
    if (playCtx) playCtx.close();
    session = null;
    els.start.disabled = false;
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

fetch("/api/interview")
  .then((response) => response.json())
  .then((info) => {
    els.title.textContent = info.title;
    els.meta.textContent = info.role + " at " + info.company;
  })
  .catch(() => {});
