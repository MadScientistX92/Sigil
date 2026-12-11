// Unit tests with a fake fetch: request shape, auth, receipt decoding, errors. Run: npm test
import { test } from "node:test";
import assert from "node:assert/strict";
import { Sigil, SigilError, decodeReceipt } from "../dist/index.js";

function fakeFetch(respond) {
  const calls = [];
  const f = async (url, init) => { calls.push({ url, init }); return respond(url, init); };
  f.calls = calls;
  return f;
}

const json = (obj, status = 200, headers = {}) =>
  new Response(JSON.stringify(obj), { status, headers: { "content-type": "application/json", ...headers } });

const b64 = (s) => btoa(String.fromCharCode(...new TextEncoder().encode(s)));

test("markImage sends multipart with auth and decodes the receipt", async () => {
  const receipt = { content_id: "abc123", modality: "image", controls_applied: ["c2pa"], rules: [],
                    still_required: {}, verify_url: "http://x/v/abc123", ruleset: "2026.11", note: "생성형 AI" };
  const f = fakeFetch(() => new Response(new Uint8Array([1, 2, 3]), { headers: {
    "content-type": "image/png", "x-sigil-content-id": "abc123", "x-sigil-receipt": b64(JSON.stringify(receipt)) } }));
  const s = new Sigil({ apiKey: "sk_sigil_test", baseUrl: "http://api.test/", fetch: f });
  const out = await s.markImage(new Uint8Array([9, 9]), { provider: "Acme", system: "img",
    jurisdictions: ["eu", "kr"], deepfake: true, visibleLabel: false });
  assert.deepEqual([...out.data], [1, 2, 3]);
  assert.equal(out.contentId, "abc123");
  assert.equal(out.contentType, "image/png");
  assert.equal(out.receipt.note, "생성형 AI");  // UTF-8 survives base64
  const { url, init } = f.calls[0];
  assert.equal(url, "http://api.test/v1/mark/image");
  assert.equal(init.method, "POST");
  assert.equal(init.headers.Authorization, "Bearer sk_sigil_test");
  const fd = init.body;
  assert.equal(fd.get("provider"), "Acme");
  assert.equal(fd.get("jurisdictions"), "eu,kr");
  assert.equal(fd.get("deepfake"), "true");
  assert.equal(fd.get("visible_label"), "false");
  assert.ok(fd.get("file") instanceof Blob);
});

test("auth-only calls fail fast without a key, public calls send no header", async () => {
  const f = fakeFetch(() => json({ ruleset: "r", required_controls: [], rules: [], disclaimer: "" }));
  const s = new Sigil({ fetch: f });
  await assert.rejects(s.markText("hi", { provider: "a", system: "b" }), (e) => e instanceof SigilError && e.status === 401);
  assert.equal(f.calls.length, 0);
  await s.rules({ modality: "text", jurisdictions: "eu", monthlyUsers: 2000000 });
  assert.equal(f.calls[0].url, "http://localhost:8000/v1/rules?modality=text&jurisdictions=eu&monthly_users=2000000");
  assert.equal(f.calls[0].init.headers.Authorization, undefined);
});

test("verify sends text, records rate-limit headers", async () => {
  const f = fakeFetch(() => json({ ai_generated: false, verdict: "none", layers: {}, record: null }, 200,
    { "x-ratelimit-limit": "30", "x-ratelimit-remaining": "29" }));
  const s = new Sigil({ fetch: f });
  const r = await s.verify("some text", { jurisdictions: ["eu"] });
  assert.equal(r.ai_generated, false);
  assert.deepEqual(s.lastRateLimit, { limit: 30, remaining: 29 });
  assert.equal(f.calls[0].init.body.get("text"), "some text");
  assert.equal(f.calls[0].init.body.get("file"), null);
});

test("errors surface status, detail and Retry-After", async () => {
  const f = fakeFetch(() => json({ detail: "rate limit exceeded" }, 429, { "retry-after": "7" }));
  const s = new Sigil({ fetch: f });
  await assert.rejects(s.verify("x"), (e) => {
    assert.ok(e instanceof SigilError);
    assert.equal(e.status, 429);
    assert.equal(e.detail, "rate limit exceeded");
    assert.equal(e.retryAfter, 7);
    return true;
  });
});

test("markText posts JSON with defaults", async () => {
  const f = fakeFetch(() => json({ text: "hi\n\nAI-generated", receipt: { content_id: "t1" } }));
  const s = new Sigil({ apiKey: "k", fetch: f });
  const r = await s.markText("hi", { provider: "a", system: "b", disclose: true });
  assert.equal(r.receipt.content_id, "t1");
  const body = JSON.parse(f.calls[0].init.body);
  assert.deepEqual(body, { text: "hi", provider: "a", system: "b", system_version: "",
                           jurisdictions: "eu,ca,in,kr", disclose: true, label_lang: "en" });
  assert.equal(f.calls[0].init.headers["Content-Type"], "application/json");
});

test("keys and usage hit the right paths", async () => {
  const f = fakeFetch(() => json({ keys: [{ id: "k1" }], revoked: "k1", org: "acme", period: "2026-11" }));
  const s = new Sigil({ apiKey: "k", fetch: f });
  assert.equal((await s.keys.list("acme"))[0].id, "k1");
  await s.keys.revoke("k/1");
  await s.usage("2026-11");
  assert.deepEqual(f.calls.map((c) => [c.init.method, c.url.replace("http://localhost:8000", "")]), [
    ["GET", "/v1/keys?org=acme"], ["DELETE", "/v1/keys/k%2F1"], ["GET", "/v1/usage?period=2026-11"]]);
});

test("decodeReceipt round-trips", () => {
  assert.deepEqual(decodeReceipt(b64('{"content_id":"z"}')), { content_id: "z" });
});

function markResponse(contentType, contentId = "m1") {
  const receipt = { content_id: contentId, modality: "x", controls_applied: [], rules: [], still_required: {},
                    verify_url: null, ruleset: "r" };
  return () => new Response(new Uint8Array([4, 5]), { headers: {
    "content-type": contentType, "x-sigil-content-id": contentId, "x-sigil-receipt": b64(JSON.stringify(receipt)) } });
}

test("markVideo posts the video form fields to /v1/mark/video", async () => {
  const f = fakeFetch(markResponse("video/mp4", "v1"));
  const s = new Sigil({ apiKey: "k", fetch: f });
  const out = await s.markVideo(new Uint8Array([1]), { provider: "Acme", system: "vid", systemVersion: "2",
    jurisdictions: "eu", deepfake: true, visibleLabel: true, labelLang: "ko", composite: true, filename: "c.mp4" });
  assert.equal(out.contentType, "video/mp4");
  assert.equal(out.contentId, "v1");
  assert.deepEqual([...out.data], [4, 5]);
  const { url, init } = f.calls[0];
  assert.equal(url, "http://localhost:8000/v1/mark/video");
  assert.equal(init.headers.Authorization, "Bearer k");
  const fd = init.body;
  assert.deepEqual(Object.fromEntries([...fd.entries()].filter(([k]) => k !== "file")), {
    provider: "Acme", system: "vid", system_version: "2", jurisdictions: "eu", deepfake: "true",
    visible_label: "true", label_lang: "ko", composite: "true" });
  assert.equal(fd.get("file").name, "c.mp4");
  assert.equal(fd.get("output_format"), null);  // video is always MP4
});

test("markAudio posts output_format and leaves image-only fields out", async () => {
  const f = fakeFetch(markResponse("audio/mpeg", "a1"));
  const s = new Sigil({ apiKey: "k", fetch: f });
  const out = await s.markAudio(new ArrayBuffer(3), { provider: "Acme", system: "tts", outputFormat: "MP3" });
  assert.equal(out.contentType, "audio/mpeg");
  assert.equal(out.receipt.content_id, "a1");
  const { url, init } = f.calls[0];
  assert.equal(url, "http://localhost:8000/v1/mark/audio");
  const fd = init.body;
  assert.equal(fd.get("output_format"), "MP3");
  assert.equal(fd.get("jurisdictions"), "eu,ca,in,kr");
  for (const k of ["visible_label", "label_lang", "composite", "deepfake", "system_version",
    "audible_disclosure", "disclosure_text", "disclosure_repeat"]) assert.equal(fd.get(k), null);
  assert.equal(fd.get("file").name, "audio");
});

test("markAudio sends the audible disclosure fields", async () => {
  const f = fakeFetch(markResponse("audio/wav", "a2"));
  const s = new Sigil({ apiKey: "k", fetch: f });
  await s.markAudio(new Uint8Array([1]), { provider: "a", system: "b", audibleDisclosure: true, labelLang: "de",
    disclosureText: "Synthetic voice.", disclosureRepeat: 45 });
  await s.markAudio(new Uint8Array([1]), { provider: "a", system: "b", deepfake: true, audibleDisclosure: false });
  await s.markAudio(new Uint8Array([1]), { provider: "a", system: "b", audibleDisclosure: "auto" });
  const [a, b, c] = f.calls.map((x) => x.init.body);
  assert.equal(a.get("audible_disclosure"), "true");
  assert.equal(a.get("label_lang"), "de");
  assert.equal(a.get("disclosure_text"), "Synthetic voice.");
  assert.equal(a.get("disclosure_repeat"), "45");
  assert.equal(b.get("disclosure_repeat"), null);
  assert.equal(b.get("audible_disclosure"), "false");
  assert.equal(c.get("audible_disclosure"), null);
});

test("media marking needs a key and gets the longer default timeout", async () => {
  const f = fakeFetch(markResponse("video/mp4"));
  await assert.rejects(new Sigil({ fetch: f }).markVideo(new Uint8Array([1]), { provider: "a", system: "b" }),
    (e) => e instanceof SigilError && e.status === 401);
  assert.equal(f.calls.length, 0);

  const delays = [];
  const orig = globalThis.setTimeout;
  globalThis.setTimeout = (fn, ms) => { delays.push(ms); return orig(fn, 0x7fffffff); };
  try {
    const s = new Sigil({ apiKey: "k", fetch: f });             // client default 30 s
    await s.markImage(new Uint8Array([1]), { provider: "a", system: "b" });
    await s.markVideo(new Uint8Array([1]), { provider: "a", system: "b" });
    await s.markAudio(new Uint8Array([1]), { provider: "a", system: "b", timeoutMs: 1234 });
    await new Sigil({ apiKey: "k", fetch: f, timeoutMs: 900000 }).markAudio(new Uint8Array([1]), { provider: "a", system: "b" });
    const before = delays.length;
    await new Sigil({ apiKey: "k", fetch: f, timeoutMs: 0 }).markVideo(new Uint8Array([1]), { provider: "a", system: "b" });
    assert.equal(delays.length, before);                      // 0 disables the timer entirely
  } finally {
    globalThis.setTimeout = orig;
  }
  assert.deepEqual(delays, [30000, 300000, 1234, 900000]);
});

test("a per-call timeout aborts the request", async () => {
  const f = fakeFetch((url, init) => new Promise((_, reject) =>
    init.signal.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError")))));
  const s = new Sigil({ apiKey: "k", fetch: f });
  await assert.rejects(s.markAudio(new Uint8Array([1]), { provider: "a", system: "b", timeoutMs: 20 }),
    (e) => e.name === "AbortError");
});

test("jobs: submit sends the mark form, wait polls until done, result decodes the receipt", async () => {
  const receipt = { content_id: "c0ffee", modality: "video", controls_applied: [], rules: [], still_required: {},
                    verify_url: "", ruleset: "r" };
  const states = ["queued", "running", "done"];
  const f = fakeFetch((url, init) => {
    if (url.endsWith("/v1/jobs/mark/video")) return json({ id: "job_1", kind: "video", status: "queued" }, 202);
    if (url.endsWith("/v1/jobs/job_1")) return json({ id: "job_1", status: states.shift(), content_id: "c0ffee" });
    if (url.endsWith("/v1/jobs/job_1/result")) return new Response(new Uint8Array([7]), { headers: {
      "content-type": "video/mp4", "x-sigil-content-id": "c0ffee", "x-sigil-receipt": b64(JSON.stringify(receipt)) } });
    return json({ detail: "nope" }, 404);
  });
  const s = new Sigil({ apiKey: "k", baseUrl: "http://api.test", fetch: f });
  const job = await s.jobs.submitVideo(new Uint8Array([1]), { provider: "A", system: "v", deepfake: true, labelLang: "ko" });
  assert.equal(job.status, "queued");
  const body = f.calls[0].init.body;
  assert.equal(body.get("deepfake"), "true");
  assert.equal(body.get("label_lang"), "ko");
  assert.equal(f.calls[0].init.headers.Authorization, "Bearer k");
  const done = await s.jobs.wait("job_1", { intervalMs: 1 });
  assert.equal(done.status, "done");
  assert.equal(f.calls.length, 4);
  const out = await s.jobs.result("job_1");
  assert.equal(f.calls[4].init.method, "GET");
  assert.deepEqual([...out.data], [7]);
  assert.equal(out.receipt.content_id, "c0ffee");
  await assert.rejects(s.jobs.get("job_x"), (e) => e instanceof SigilError && e.status === 404);
});

test("jobs.wait gives up after its timeout", async () => {
  const f = fakeFetch(() => json({ id: "job_2", status: "running" }));
  const s = new Sigil({ apiKey: "k", fetch: f });
  await assert.rejects(s.jobs.wait("job_2", { intervalMs: 1, timeoutMs: 5 }), (e) => e.status === 408);
});
