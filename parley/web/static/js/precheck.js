(function () {
  "use strict";

  const byId = (id) => document.getElementById(id);
  const setup = byId("setup");
  const checks = byId("checks");
  const startBtn = byId("start-btn");
  if (!setup || !checks || !startBtn) return;

  const micBtn = byId("mic-btn");
  const speakerBtn = byId("speaker-btn");
  const speakerOk = byId("speaker-ok");
  const meter = byId("mic-level");
  const consentBox = byId("consent");
  const canStart = startBtn.dataset.canStart === "1";
  const state = { browser: false, mic: false, speakers: false };

  function setStatus(id, ok, text) {
    const element = byId(id);
    element.textContent = text;
    element.className = "status" + (ok === true ? " ok" : ok === false ? " bad" : "");
  }

  function refresh() {
    const consented = !consentBox || consentBox.checked;
    startBtn.disabled = !(
      canStart &&
      consented &&
      state.browser &&
      state.mic &&
      state.speakers
    );
  }

  function audioContextClass() {
    return window.AudioContext || window.webkitAudioContext;
  }

  async function runBrowserCheck() {
    const problems = [];
    if (!window.isSecureContext) {
      problems.push("Open this site over HTTPS or on localhost so the microphone can be used.");
    }
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      problems.push("Your browser cannot access the microphone.");
    }
    if (!audioContextClass()) problems.push("Your browser does not support Web Audio.");
    if (typeof window.AudioWorkletNode === "undefined") {
      problems.push("Your browser is too old. Use a recent Chrome, Edge, Firefox or Safari.");
    }
    if (typeof window.WebSocket === "undefined") {
      problems.push("Your browser does not support WebSockets.");
    }
    if (problems.length === 0) {
      try {
        const devices = await navigator.mediaDevices.enumerateDevices();
        if (!devices.some((device) => device.kind === "audioinput")) {
          problems.push("No microphone was found. Plug one in and reload this page.");
        }
      } catch (err) {
        console.debug(err);
      }
    }
    return problems;
  }

  let micBusy = false;

  async function testMicrophone() {
    if (micBusy) return;
    micBusy = true;
    micBtn.disabled = true;
    state.mic = false;
    setStatus("st-mic", null, "Waiting for permission");
    let stream = null;
    let context = null;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const Context = audioContextClass();
      context = new Context();
      const source = context.createMediaStreamSource(stream);
      const analyser = context.createAnalyser();
      analyser.fftSize = 1024;
      source.connect(analyser);
      const samples = new Float32Array(analyser.fftSize);
      setStatus("st-mic", null, "Say a few words");
      const started = performance.now();
      let loud = 0;
      await new Promise((resolve) => {
        function tick() {
          analyser.getFloatTimeDomainData(samples);
          let sum = 0;
          for (let i = 0; i < samples.length; i++) sum += samples[i] * samples[i];
          const rms = Math.sqrt(sum / samples.length);
          meter.style.width = Math.min(100, rms * 600) + "%";
          if (rms > 0.02) loud += 1;
          if (loud >= 12 || performance.now() - started > 12000) {
            resolve();
            return;
          }
          requestAnimationFrame(tick);
        }
        tick();
      });
      if (loud >= 12) {
        state.mic = true;
        setStatus("st-mic", true, "Working");
      } else {
        setStatus("st-mic", false, "We could not hear you. Check your microphone and try again.");
      }
    } catch (error) {
      const name = error && error.name;
      if (name === "NotAllowedError" || name === "SecurityError") {
        setStatus("st-mic", false, "Microphone access is blocked. Allow it in your browser settings and try again.");
      } else if (name === "NotFoundError" || name === "OverconstrainedError") {
        setStatus("st-mic", false, "No microphone was found.");
      } else {
        setStatus("st-mic", false, "The microphone could not be used.");
      }
    } finally {
      if (stream) stream.getTracks().forEach((track) => track.stop());
      if (context) context.close();
      meter.style.width = "0%";
      micBusy = false;
      micBtn.disabled = false;
      micBtn.textContent = state.mic ? "Test again" : "Test microphone";
      refresh();
    }
  }

  async function playSound() {
    speakerBtn.disabled = true;
    state.speakers = false;
    speakerOk.hidden = true;
    try {
      const Context = audioContextClass();
      const context = new Context();
      await context.resume();
      const oscillator = context.createOscillator();
      const gain = context.createGain();
      oscillator.frequency.value = 523;
      gain.gain.value = 0.12;
      oscillator.connect(gain);
      gain.connect(context.destination);
      oscillator.start();
      oscillator.stop(context.currentTime + 0.7);
      oscillator.onended = () => {
        context.close();
        speakerBtn.disabled = false;
        speakerBtn.textContent = "Play again";
        speakerOk.hidden = false;
        setStatus("st-speaker", null, "Did you hear the sound?");
      };
    } catch (error) {
      console.debug(error);
      speakerBtn.disabled = false;
      setStatus("st-speaker", false, "The sound could not be played.");
    }
    refresh();
  }

  micBtn.addEventListener("click", testMicrophone);
  speakerBtn.addEventListener("click", playSound);
  speakerOk.addEventListener("click", () => {
    state.speakers = true;
    speakerOk.hidden = true;
    setStatus("st-speaker", true, "Working");
    refresh();
  });
  if (consentBox) consentBox.addEventListener("change", refresh);

  Promise.all([
    runBrowserCheck(),
    new Promise((resolve) => setTimeout(resolve, 700)),
  ]).then(([problems]) => {
    setup.hidden = true;
    checks.hidden = false;
    if (problems.length) {
      setStatus("st-browser", false, problems[0]);
      micBtn.disabled = true;
      speakerBtn.disabled = true;
    } else {
      state.browser = true;
      setStatus("st-browser", true, "Ready");
    }
    refresh();
  });
})();
