// End-to-end audio/video marking against a running Sigil server. Driven by tests/test_js_sdk.py (needs ffmpeg).
// Usage: node e2e_media.mjs <baseUrl> <apiKey> <wav path> <mp4 path>
import { readFileSync } from "node:fs";
import assert from "node:assert/strict";
import { Sigil, SigilError } from "../dist/index.js";

const [baseUrl, apiKey, wavPath, mp4Path] = process.argv.slice(2);
const sigil = new Sigil({ baseUrl, apiKey });
const pub = new Sigil({ baseUrl });

const voice = await sigil.markAudio(readFileSync(wavPath), { provider: "Acme AI", system: "acme-tts",
  jurisdictions: ["eu", "kr"], deepfake: true, outputFormat: "FLAC", filename: "voice.wav", audibleDisclosure: false });
assert.equal(voice.contentType, "audio/flac");
assert.equal(voice.contentId, voice.receipt.content_id);
assert.equal(voice.receipt.modality, "audio");
assert.ok(voice.receipt.still_required.visible_label, "deepfake audio without the spoken notice still needs a disclosure");
const va = await pub.verify(new Blob([voice.data], { type: voice.contentType }), { filename: "voice.flac" });
assert.equal(va.ai_generated, true);
assert.equal(va.watermark.content_id, voice.contentId);

const clip = await sigil.markVideo(readFileSync(mp4Path), { provider: "Acme AI", system: "acme-video",
  jurisdictions: ["eu"], filename: "clip.mp4" });
assert.equal(clip.contentType, "video/mp4");
assert.equal(clip.receipt.modality, "video");
const vv = await pub.verify(clip.data, { filename: "clip.mp4" });
assert.equal(vv.ai_generated, true);
assert.equal(vv.watermark.content_id, clip.contentId);
assert.ok(vv.watermark.found_in.includes("frames"));

const job = await sigil.jobs.submitAudio(readFileSync(wavPath), { provider: "Acme AI", system: "acme-tts",
  outputFormat: "MP3", filename: "voice.wav" });
assert.equal(job.kind, "audio");
const finished = await sigil.jobs.wait(job.id, { intervalMs: 100, timeoutMs: 120_000 });
assert.equal(finished.status, "done", finished.error ?? "");
const jobOut = await sigil.jobs.result(job.id);
assert.equal(jobOut.contentType, "audio/mpeg");
assert.equal(jobOut.contentId, finished.content_id);
const vj = await pub.verify(jobOut.data, { filename: "voice.mp3" });
assert.equal(vj.watermark.content_id, finished.content_id);
assert.deepEqual((await sigil.jobs.list()).map((j) => j.id), [job.id]);
await assert.rejects(pub.jobs.get(job.id), (e) => e.status === 401);

const u = await sigil.usage();
assert.equal(u.metrics["mark.audio"], 2);
assert.equal(u.metrics["mark.video"], 1);

await assert.rejects(pub.markAudio(readFileSync(wavPath), { provider: "a", system: "b" }), (e) => e.status === 401);
await assert.rejects(sigil.markAudio(new Uint8Array([1, 2, 3]), { provider: "a", system: "b" }),
  (e) => e instanceof SigilError && e.status === 422);

console.log("e2e media ok");
