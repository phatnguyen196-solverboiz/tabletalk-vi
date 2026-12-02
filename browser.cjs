// Run with a warm local desk and playwright-core installed.
const { chromium } = require("playwright-core");
const assert = require("node:assert/strict");

(async () => {
  const browser = await chromium.launch({
    headless: true,
    executablePath: process.env.CHROME_PATH || undefined,
    args: ["--autoplay-policy=no-user-gesture-required"],
  });
  try {
    const page = await browser.newPage();
    const errors = [];
    page.on("pageerror", (e) => errors.push(e.message));
    await page.addInitScript(() => {
      // Supply a controllable microphone waveform through the real capture and AudioWorklet pipeline.
      const realStart = AudioBufferSourceNode.prototype.start,
        realStop = AudioBufferSourceNode.prototype.stop;
      window.events = { starts: 0, stops: 0 };
      AudioBufferSourceNode.prototype.start = function (...args) {
        window.events.starts++;
        return realStart.apply(this, args);
      };
      AudioBufferSourceNode.prototype.stop = function (...args) {
        window.events.stops++;
        return realStop.apply(this, args);
      };
      navigator.mediaDevices.getUserMedia = async () => {
        const ctx = new AudioContext();
        await ctx.resume();
        const destination = ctx.createMediaStreamDestination(),
          oscillator = ctx.createOscillator(),
          gain = ctx.createGain();
        gain.gain.value = 0;
        oscillator.connect(gain).connect(destination);
        oscillator.start();
        window.speakIntoMic = () => {
          gain.gain.value = 0.15;
          setTimeout(() => (gain.gain.value = 0), 180);
        };
        return destination.stream;
      };
    });
    await page.goto(process.env.DESK_URL || "http://127.0.0.1:8765");
    await page.getByRole("button", { name: "Enable microphone" }).click();
    await page.getByRole("button", { name: "Mute microphone" }).waitFor();
    await page.getByRole("button", { name: "Send", exact: true }).click();
    await page.waitForFunction(
      () => window.events.starts > 0,
      {},
      { timeout: 30000 },
    );
    assert.equal(await page.locator("#hour").innerText(), "19");
    const interruption = await page.evaluate(async () => {
      const before = window.events.stops,
        start = performance.now();
      window.speakIntoMic();
      for (let i = 0; i < 100; i++) {
        if (window.events.stops > before)
          return Math.round(performance.now() - start);
        await new Promise((resolve) => setTimeout(resolve, 15));
      }
      throw Error("VAD did not stop active playback");
    });
    await page.getByRole("button", { name: "Mute microphone" }).click();
    await page.locator("#message").fill("Đổi sang 20 giờ");
    await page.locator("#send").click();
    await page.waitForFunction(
      () => document.querySelector("#hour").textContent === "20",
    );
    await page.locator("#message").fill("Xác nhận");
    await page.locator("#send").click();
    await page.waitForFunction(() =>
      document.querySelector("#reference").textContent.startsWith("Confirmed"),
    );
    await page.setViewportSize({ width: 390, height: 844 });
    assert.ok(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    );
    assert.deepEqual(errors, []);
    console.log(
      JSON.stringify({
        test: "Synthetic microphone onset to Web Audio stop; corrected and confirmed via text",
        interrupt_ms: interruption,
      }),
    );
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
