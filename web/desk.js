const el = (id) => document.getElementById(id);
const ws = new WebSocket(
  (location.protocol === "https:" ? "wss://" : "ws://") + location.host + "/ws",
);
let playback,
  capture,
  stream,
  worklet,
  turn = 0,
  muted = false,
  queued = 0,
  first = false,
  lastPause = 0;
const sources = new Set();
let ticket = 0,
  acknowledged = 0;
let modelFirstToken = null;
function timingChart(stages) {
  const maximum = Math.max(1, ...stages.map(([, ms]) => ms));
  const rows = stages.map(([label, ms]) => {
    const row = document.createElement("span"),
      bar = document.createElement("meter");
    bar.min = 0;
    bar.max = maximum;
    bar.value = ms;
    bar.setAttribute("aria-label", label);
    row.append(
      document.createTextNode(label + " "),
      bar,
      document.createTextNode(" " + Math.round(ms) + " ms"),
    );
    row.style.display = "block";
    return row;
  });
  el("timing").replaceChildren(...rows);
}
function stopAudio() {
  for (const source of sources) {
    try {
      source.stop();
    } catch {}
  }
  sources.clear();
  queued = 0;
}
function cut() {
  muted = true;
  stopAudio();
  if (ws.readyState === 1)
    ws.send(JSON.stringify({ kind: "interrupt", ticket: ++ticket }));
}
async function enablePlayback() {
  playback ??= new AudioContext();
  await playback.resume();
}
function log(who, message) {
  const row = document.createElement("li"),
    name = document.createElement("b");
  name.textContent = who;
  row.append(name, document.createTextNode(message));
  el("log").append(row);
}
ws.onopen = () => {
  el("network").textContent = "Desk connected";
  for (const id of ["mic", "send", "interrupt"]) el(id).disabled = false;
};
async function stopMic() {
  worklet?.disconnect();
  stream?.getTracks().forEach((track) => track.stop());
  if (capture && capture.state !== "closed") await capture.close();
  stream = null;
  capture = null;
  el("mic").textContent = "Enable microphone";
}
ws.onclose = () => {
  stopAudio();
  stopMic();
  el("network").textContent = "Desk disconnected";
  for (const id of ["mic", "send", "interrupt"]) el(id).disabled = true;
};
ws.onmessage = ({ data }) => {
  const m = JSON.parse(data);
  if (m.kind === "stop") {
    stopAudio();
    turn = m.turn;
    if (m.ticket != null) acknowledged = m.ticket;
    return;
  }
  if (m.kind === "partial") {
    el("partial").textContent = m.text;
    return;
  }
  if (m.kind === "reply") {
    if (acknowledged < ticket) return;
    modelFirstToken = m.llm_ttft_ms;
    turn = m.turn;
    muted = false;
    first = true;
    el("partial").textContent = "";
    log("Guest", m.heard);
    log("Host", m.text);
    for (const k of ["size", "day", "hour"])
      el(k).textContent = m.slots[k] ?? "—";
    el("reference").textContent = m.ref
      ? "Confirmed · " + m.ref
      : "Awaiting confirmation";
    return;
  }
  if (m.kind === "error") {
    el("status").textContent = m.message;
    return;
  }
  if (m.kind !== "audio" || m.turn !== turn || muted || !playback) return;
  const bytes = Uint8Array.from(atob(m.pcm), (v) => v.charCodeAt(0)),
    pcm = new DataView(bytes.buffer);
  const buffer = playback.createBuffer(1, bytes.length / 2, m.rate),
    samples = buffer.getChannelData(0);
  for (let i = 0; i < samples.length; i++)
    samples[i] = pcm.getInt16(i * 2, true) / 32768;
  const source = playback.createBufferSource();
  source.buffer = buffer;
  source.connect(playback.destination);
  queued = Math.max(playback.currentTime, queued);
  source.start(queued);
  queued += buffer.duration;
  sources.add(source);
  source.onended = () => sources.delete(source);
  if (first) {
    first = false;
    const stages = [
      ["Planner", m.plan_ms],
      ["First phrase TTS", m.synthesis_elapsed_ms],
    ];
    if (modelFirstToken != null)
      stages.push(["Model first token", modelFirstToken]);
    if (lastPause)
      stages.push([
        "Pause to first scheduled audio",
        performance.now() - lastPause,
      ]);
    timingChart(stages);
  }
};
document.querySelector("form").onsubmit = async (e) => {
  e.preventDefault();
  const text = el("message").value.trim();
  if (!text || ws.readyState !== 1) return;
  await enablePlayback();
  cut();
  lastPause = 0;
  ws.send(JSON.stringify({ kind: "text", text }));
  el("message").value = "";
};
el("interrupt").onclick = cut;
el("mic").onclick = async () => {
  if (stream) {
    await stopMic();
    return;
  }
  try {
    await enablePlayback();
    stream = await navigator.mediaDevices.getUserMedia({
      audio: {
        echoCancellation: true,
        noiseSuppression: true,
        channelCount: 1,
      },
    });
    capture = new AudioContext({ sampleRate: 16000 });
    await capture.resume();
    await capture.audioWorklet.addModule("/assets/microphone.js");
    worklet = new AudioWorkletNode(capture, "voice-frames");
    capture.createMediaStreamSource(stream).connect(worklet);
    const gain = capture.createGain();
    gain.gain.value = 0;
    worklet.connect(gain).connect(capture.destination);
    worklet.port.onmessage = ({ data }) => {
      if (ws.readyState !== 1) return;
      if (data === "speech") {
        lastPause = 0;
        cut();
        return;
      }
      if (data === "pause") {
        lastPause = performance.now() - 200;
        return;
      }
      if (ws.bufferedAmount < 131072) ws.send(data);
    };
    el("mic").textContent = "Mute microphone";
    el("status").textContent =
      "Microphone active · headphones improve interruption detection.";
  } catch (err) {
    await stopMic();
    el("status").textContent =
      "Microphone unavailable. Use the text field. " + err.message;
  }
};
