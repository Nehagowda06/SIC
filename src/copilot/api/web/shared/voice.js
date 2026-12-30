// Asking by voice. The sound goes to our own server only, and is not kept there.
import { api, h, put } from "./dom.js";
import { icon } from "./ui.js";

const RATE = 16000, LONGEST_S = 20, QUIET_S = 1.6, LOUD = 0.012;

// One channel, 16 bits, 16,000 values a second: the form the server reads.
async function asWav(parts, rate) {
  const long = parts.reduce((n, p) => n + p.length, 0);
  const all = new Float32Array(long);
  let at = 0;
  for (const p of parts) { all.set(p, at); at += p.length; }
  let sound = all;
  if (rate !== RATE && long) {                              // the browser filters out the high tones for us
    const to = new OfflineAudioContext(1, Math.ceil(long * RATE / rate), RATE), source = to.createBufferSource();
    source.buffer = to.createBuffer(1, long, rate);
    source.buffer.copyToChannel(all, 0);
    source.connect(to.destination);
    source.start();
    sound = (await to.startRendering()).getChannelData(0);
  }
  const n = Math.min(sound.length, RATE * LONGEST_S), out = new DataView(new ArrayBuffer(44 + n * 2));
  const word = (i, text) => [...text].forEach((c, k) => out.setUint8(i + k, c.charCodeAt(0)));
  word(0, "RIFF"); out.setUint32(4, 36 + n * 2, true); word(8, "WAVEfmt "); out.setUint32(16, 16, true);
  out.setUint16(20, 1, true); out.setUint16(22, 1, true); out.setUint32(24, RATE, true); out.setUint32(28, RATE * 2, true);
  out.setUint16(32, 2, true); out.setUint16(34, 16, true); word(36, "data"); out.setUint32(40, n * 2, true);
  for (let i = 0; i < n; i++) out.setInt16(44 + i * 2, Math.max(-1, Math.min(1, sound[i])) * 32767, true);
  return new Blob([out], { type: "audio/wav" });
}

// Collects sound until `stop`, or until somebody has spoken and is quiet again.
async function record(onEnd) {
  const mic = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
  const ctx = new AudioContext(), source = ctx.createMediaStreamSource(mic), tap = ctx.createScriptProcessor(4096, 1, 1), parts = [];
  let spoke = false, quiet = 0, seconds = 0, done = false;
  const stop = async (use = true) => {
    if (done) return;
    done = true;
    tap.disconnect(); source.disconnect();
    mic.getTracks().forEach((t) => t.stop());               // the browser's own sign for the microphone goes out
    const rate = ctx.sampleRate;
    await ctx.close();
    onEnd(use ? await asWav(parts, rate) : null);
  };
  tap.onaudioprocess = (e) => {
    const x = e.inputBuffer.getChannelData(0), took = x.length / ctx.sampleRate;
    parts.push(new Float32Array(x));
    const loud = Math.sqrt(x.reduce((n, v) => n + v * v, 0) / x.length) > LOUD;
    spoke ||= loud;
    quiet = loud ? 0 : quiet + took;
    seconds += took;
    if ((spoke && quiet > QUIET_S) || seconds >= LONGEST_S - 0.5) stop();
  };
  source.connect(tap);
  tap.connect(ctx.destination);
  return stop;
}

// A phone that opened the page without https may not use the microphone. Its own recorder app still works.
async function fromFile(file) {
  const ctx = new AudioContext();
  try {
    const b = await ctx.decodeAudioData(await file.arrayBuffer());
    return await asWav([b.getChannelData(0)], b.sampleRate);
  } catch { throw new Error("I cannot read this recording. Please type your question."); } finally { ctx.close(); }
}

// `button` listens, `note` says what happens. `ask(text)` when it is sure, `check(text)` when the person should look first.
export function voice({ button, note, path, ask, check }) {
  let stop = null;
  const say = (...what) => { note.hidden = !what.length; put(note, what); };
  const show = (name, label, on = false) => { button.replaceChildren(icon(name)); button.setAttribute("aria-label", label); button.classList.toggle("listening", on); };
  const idle = () => { stop = null; button.disabled = false; show("mic", "Ask by voice"); };
  const send = async (sound) => {
    idle();
    if (!sound) return say();
    button.disabled = true;
    say("One moment.");
    try {
      const heard = await api(path(), { method: "POST", body: sound });
      say();
      if (!heard.text) say("I did not hear any words. Please try again, or type your question.");
      else if (heard.ask_now) ask(heard.text);
      else { say("I may have misheard. Is this right? Change it if not, then send it."); check(heard.text); }
    } catch (e) { say(e.message); }
    idle();
  };
  const file = h("input", { type: "file", accept: "audio/*", capture: "user", hidden: true, onchange: async () => {
    const f = file.files[0];
    file.value = "";
    if (f) try { await send(await fromFile(f)); } catch (e) { say(e.message); }
  } });
  button.after(file);
  button.addEventListener("click", async () => {
    if (stop) return stop();
    if (!navigator.mediaDevices?.getUserMedia) return file.click();
    button.disabled = true;
    try {
      stop = await record(send);
      button.disabled = false;
      show("stop", "I am done speaking", true);
      say("I am listening. Press again when you are done.");
    } catch { idle(); say("I cannot use the microphone. Allow it in your browser, or type your question."); }
  });
  idle();
  return { cancel: () => { stop?.(false); say(); } };
}
