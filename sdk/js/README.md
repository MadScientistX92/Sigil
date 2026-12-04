# @sigil-ai/sdk

TypeScript client for the [Sigil](../../README.md) API. Zero dependencies: it uses the platform `fetch`,
`FormData` and `Blob`, so it runs on Node 18+, browsers, Next.js (Node and Edge runtimes), Deno, Bun and
Cloudflare Workers.

> Not on npm yet. Until it is, build it from this folder: `npm install && npm run build`, then
> `npm install /path/to/sigil/sdk/js` in your app.

## Next.js: mark every generated image (one call)

```ts
// app/api/generate/route.ts
import { Sigil } from "@sigil-ai/sdk";

const sigil = new Sigil({ apiKey: process.env.SIGIL_API_KEY, baseUrl: process.env.SIGIL_URL });

export async function POST(req: Request) {
  const png = await generateImage(await req.json());          // your model call
  const { data, contentType, contentId } = await sigil.markImage(png, {
    provider: "Acme AI", system: "acme-img", jurisdictions: ["eu", "ca", "in", "kr"],
  });
  return new Response(data, { headers: { "Content-Type": contentType, "X-Sigil-Content-Id": contentId } });
}
```

Keep the API key on the server. Only `verify`, `rules` and `record` are safe to call from a browser.

## API

| Method | Server route | Key |
|---|---|---|
| `markImage(file, { provider, system, jurisdictions?, deepfake?, visibleLabel?, labelLang?, outputFormat?, composite? })` → `{ data, contentType, contentId, receipt }` | `POST /v1/mark/image` | yes |
| `markVideo(file, { provider, system, jurisdictions?, deepfake?, visibleLabel?, labelLang?, composite? })` → `{ data, contentType, contentId, receipt }` (always `video/mp4`) | `POST /v1/mark/video` | yes |
| `markAudio(file, { provider, system, jurisdictions?, deepfake?, outputFormat? })` → `{ data, contentType, contentId, receipt }` (`outputFormat`: `WAV`, `FLAC`, `MP3`, `M4A`; default keeps the input format, else WAV) | `POST /v1/mark/audio` | yes |
| `jobs.submitVideo(file, opts)`, `jobs.submitAudio(file, opts)` → `Job` (same options as `markVideo` / `markAudio`) | `POST /v1/jobs/mark/video`, `/audio` | yes |
| `jobs.get(id)`, `jobs.list()`, `jobs.wait(id, { intervalMs?, timeoutMs? })` → `Job`; `jobs.result(id)` → `{ data, contentType, contentId, receipt }` | `GET /v1/jobs/{id}`, `/v1/jobs`, `/v1/jobs/{id}/result` | yes |
| `markText(text, { provider, system, disclose?, labelLang? })` → `{ text, receipt }` | `POST /v1/mark/text` | yes |
| `verify(fileOrText, { jurisdictions?, deepfake?, monthlyUsers? })` → report | `POST /v1/verify` | optional (higher rate limit) |
| `rules({ modality?, jurisdictions?, deepfake?, monthlyUsers? })` | `GET /v1/rules` | no |
| `record(contentId)` | `GET /v/{id}` | no |
| `usage(period?)`, `evidence()` | `GET /v1/usage`, `GET /v1/evidence` | yes |
| `keys.create({ name? })`, `keys.list()`, `keys.revoke(id)` | `/v1/keys` | yes |

`file` can be a `Blob`/`File`, `ArrayBuffer`, `Uint8Array` or Node `Buffer`. `jurisdictions` takes an array or a
comma-separated string and defaults to all four.

Every non-2xx response throws `SigilError` with `status`, `detail` and, on 429, `retryAfter` (seconds). After a
`verify` call, `sigil.lastRateLimit` holds `{ limit, remaining }`. `timeoutMs` (default 30000) aborts slow requests;
`markVideo` and `markAudio` wait at least 5 minutes (`MEDIA_TIMEOUT_MS`) because the server re-encodes the whole
file, and every mark call takes its own `timeoutMs` to override that. Uploads are capped at 25 MB / 10 minutes
by the server.

Long clips, or functions with short execution limits (Edge, serverless): use background jobs. Uploads go up to
200 MB (server setting `SIGIL_JOB_MAX_MB`; still 10 minutes of media), the submit call returns at once, and you
poll or come back later. Results are kept for 24 hours after the job finishes.

```ts
const job = await sigil.jobs.submitVideo(bigMp4, { provider: "Acme AI", system: "acme-video" });
// store job.id; later (or in a background worker):
const done = await sigil.jobs.wait(job.id);              // polls every 2 s, gives up after 30 min
if (done.status === "failed") throw new Error(done.error!);
const { data, receipt } = await sigil.jobs.result(job.id);
```

Audio deepfakes: Sigil watermarks and signs the file but does not add an audible disclosure. When a rule needs
one, `receipt.still_required` says so; play or prepend your own spoken notice. `verify` on a video reports
`watermark.found_in` (`"frames"` and/or `"audio"`).

```ts
const voice = await sigil.markAudio(wav, { provider: "Acme AI", system: "acme-tts", deepfake: true, outputFormat: "MP3" });
if (Object.keys(voice.receipt.still_required).length) {
  // e.g. EU Art. 50(4) / Korea: add an audible "this voice is AI-generated" notice in your player
}
```

## Tests

```bash
npm test                     # unit tests with a fake fetch
pytest -q tests/test_js_sdk.py   # from the repo root: unit + end-to-end against a live server (audio/video e2e needs ffmpeg)
```

Apache-2.0.
