/**
 * Sigil JS/TS SDK. Zero dependencies: uses the platform `fetch`, `FormData` and `Blob`, so it runs on
 * Node 18+, browsers, Next.js (Node and Edge runtimes), Deno, Bun and Cloudflare Workers.
 *
 *   import { Sigil } from "@sigil-ai/sdk";
 *   const sigil = new Sigil({ apiKey: process.env.SIGIL_API_KEY, baseUrl: process.env.SIGIL_URL });
 *   const { data, receipt } = await sigil.markImage(png, { provider: "Acme AI", system: "acme-img" });
 *   const clip = await sigil.markVideo(mp4, { provider: "Acme AI", system: "acme-video" });
 *   const voice = await sigil.markAudio(wav, { provider: "Acme AI", system: "acme-tts", outputFormat: "MP3" });
 */

export type Jurisdiction = "eu" | "ca" | "in" | "kr";
export type Modality = "image" | "text" | "audio" | "video";
export type FileInput = Blob | ArrayBuffer | ArrayBufferView;

export interface SigilOptions {
  /** `sk_sigil_...` key. Optional for the public endpoints (`verify`, `rules`, `record`). */
  apiKey?: string;
  /** Sigil server URL. Defaults to http://localhost:8000. */
  baseUrl?: string;
  /** Custom fetch (tests, proxies, older runtimes). Defaults to globalThis.fetch. */
  fetch?: typeof fetch;
  /** Abort a request after this many milliseconds. 0 disables. Default 30000. */
  timeoutMs?: number;
}

export interface Rule {
  id: string;
  jurisdiction: string;
  [k: string]: unknown;
}

export interface Receipt {
  content_id: string;
  modality: string;
  controls_applied: string[];
  rules: Rule[];
  still_required: Record<string, string>;
  verify_url: string | null;
  ruleset: string;
}

export interface MarkCommon {
  provider: string;
  system: string;
  systemVersion?: string;
  jurisdictions?: Jurisdiction[] | string;
  /** Abort this request after this many milliseconds (0 disables). Overrides the client's `timeoutMs`. */
  timeoutMs?: number;
}

export interface MarkImageOptions extends MarkCommon {
  deepfake?: boolean;
  monthlyUsers?: number;
  /** "auto" (default) lets the rules decide whether a visible label is required. */
  visibleLabel?: boolean | "auto";
  labelLang?: string;
  outputFormat?: "PNG" | "JPEG" | "WEBP";
  /** AI edit of a real photo, rather than fully generated. */
  composite?: boolean;
  filename?: string;
}

export interface MarkFileResult {
  /** The marked file bytes. */
  data: Uint8Array;
  contentType: string;
  contentId: string;
  receipt: Receipt;
}

export type MarkImageResult = MarkFileResult;

/**
 * Video: every frame and the first audio track are watermarked, the result is re-encoded to H.264 MP4 and
 * C2PA-signed. Marking runs at roughly real time for 720p, so these calls default to a 5 minute timeout.
 */
export interface MarkVideoOptions extends MarkCommon {
  deepfake?: boolean;
  monthlyUsers?: number;
  /** "auto" (default) lets the rules decide whether a visible label is burned into the frames. */
  visibleLabel?: boolean | "auto";
  labelLang?: string;
  composite?: boolean;
  filename?: string;
}

export type AudioFormat = "WAV" | "FLAC" | "MP3" | "M4A";

/**
 * Audio: spread-spectrum watermark + C2PA. Sigil does not add an audible disclosure: for deepfake audio,
 * `receipt.still_required` says when one is needed. Defaults to a 5 minute timeout.
 */
export interface MarkAudioOptions extends MarkCommon {
  deepfake?: boolean;
  monthlyUsers?: number;
  /** Output container. Default: the input's format if it is one of these, otherwise WAV. */
  outputFormat?: AudioFormat;
  filename?: string;
}

export type JobStatus = "queued" | "running" | "done" | "failed";

/** A background mark job (`sigil.jobs`), for clips too big or slow for `markVideo` / `markAudio`. */
export interface Job {
  id: string;
  kind: "video" | "audio";
  status: JobStatus;
  created_at: number;
  started_at: number | null;
  finished_at: number | null;
  input_bytes: number;
  content_id: string | null;
  /** Set when `status` is "failed". */
  error: string | null;
  /** Set when `status` is "done". */
  receipt?: Receipt;
  /** Unix seconds after which the server deletes a finished job and its file. */
  expires_at?: number;
}

export interface WaitOptions {
  /** Poll interval (default 2000 ms). */
  intervalMs?: number;
  /** Give up after this long (default 30 min). */
  timeoutMs?: number;
}

export interface MarkTextOptions extends MarkCommon {
  /** Append a localized "AI-generated" disclosure line. */
  disclose?: boolean;
  labelLang?: string;
}

export interface MarkTextResult {
  text: string;
  receipt: Receipt;
}

export interface VerifyOptions {
  jurisdictions?: Jurisdiction[] | string;
  deepfake?: boolean;
  monthlyUsers?: number;
  filename?: string;
}

export interface VerifyReport {
  ai_generated: boolean;
  verdict: string;
  layers: Record<string, string>;
  record: Record<string, unknown> | null;
  compliance?: Record<string, unknown>;
  c2pa?: Record<string, unknown>;
  watermark?: {
    found: boolean;
    content_id?: string;
    confidence?: number;
    scheme?: string;
    /** Video only: where the mark was found ("frames" and/or "audio"). */
    found_in?: ("frames" | "audio")[];
    [k: string]: unknown;
  };
  match_score?: number;
  [k: string]: unknown;
}

export interface RulesQuery {
  modality?: Modality;
  jurisdictions?: Jurisdiction[] | string;
  deepfake?: boolean;
  monthlyUsers?: number;
}

export interface RulesResult {
  ruleset: string;
  required_controls: unknown;
  rules: (Rule & { status: string })[];
  disclaimer: string;
}

export interface ApiKey {
  id: string;
  org: string;
  name: string;
  /** Only present right after creation. Sigil stores just the hash. */
  key?: string;
  [k: string]: unknown;
}

export interface Usage {
  org: string;
  period: string;
  /** e.g. { "mark.image": 12, "verify.image": 40 } */
  metrics: Record<string, number>;
  total: number;
}

export interface RateLimitInfo {
  limit: number;
  remaining: number;
}

/** Thrown for any non-2xx response. `retryAfter` (seconds) is set on 429. */
export class SigilError extends Error {
  readonly status: number;
  readonly detail: unknown;
  readonly retryAfter?: number;

  constructor(status: number, detail: unknown, retryAfter?: number) {
    const msg = typeof detail === "string" ? detail : JSON.stringify(detail);
    super(`Sigil API ${status}: ${msg}`);
    this.name = "SigilError";
    this.status = status;
    this.detail = detail;
    this.retryAfter = retryAfter;
  }
}

const DEFAULT_URL = "http://localhost:8000";
/** Default timeout for video/audio marking, which re-encodes the whole file server-side. */
export const MEDIA_TIMEOUT_MS = 300_000;

function juris(j: Jurisdiction[] | string | undefined): string {
  if (j === undefined) return "eu,ca,in,kr";
  return Array.isArray(j) ? j.join(",") : j;
}

function toBlob(input: FileInput): Blob {
  if (input instanceof Blob) return input;
  if (input instanceof ArrayBuffer) return new Blob([input]);
  const v = input as ArrayBufferView;
  // Copy into a plain ArrayBuffer so SharedArrayBuffer-backed views and offsets are handled.
  return new Blob([new Uint8Array(v.buffer, v.byteOffset, v.byteLength).slice()]);
}

/** Decode the base64 JSON in X-Sigil-Receipt (UTF-8 safe, no Buffer needed). */
export function decodeReceipt(b64: string): Receipt {
  const bin = atob(b64);
  const bytes = Uint8Array.from(bin, (c) => c.charCodeAt(0));
  return JSON.parse(new TextDecoder().decode(bytes));
}

export class Sigil {
  readonly baseUrl: string;
  /** Rate-limit headers from the most recent `verify` call. */
  lastRateLimit?: RateLimitInfo;
  private readonly apiKey?: string;
  private readonly fetchImpl: typeof fetch;
  private readonly timeoutMs: number;

  readonly keys = {
    create: (opts: { name?: string; org?: string } = {}): Promise<ApiKey> =>
      this.json("POST", "/v1/keys", { body: JSON.stringify(opts), auth: true, contentType: "application/json" }),
    list: async (org?: string): Promise<ApiKey[]> =>
      (await this.json<{ keys: ApiKey[] }>("GET", "/v1/keys" + (org ? `?org=${encodeURIComponent(org)}` : ""),
        { auth: true })).keys,
    revoke: (id: string): Promise<{ revoked: string }> =>
      this.json("DELETE", `/v1/keys/${encodeURIComponent(id)}`, { auth: true }),
  };

  /**
   * Background jobs: upload (up to the server's job limit, 200 MB by default), get a job back at once, then
   * `wait` and download the `result`. Use these for long clips or from functions with short execution limits.
   */
  readonly jobs = {
    submitVideo: (file: FileInput, opts: MarkVideoOptions): Promise<Job> =>
      this.json("POST", "/v1/jobs/mark/video", { body: this.videoForm(file, opts), auth: true,
        timeoutMs: opts.timeoutMs ?? this.mediaTimeout() }),
    submitAudio: (file: FileInput, opts: MarkAudioOptions): Promise<Job> =>
      this.json("POST", "/v1/jobs/mark/audio", { body: this.audioForm(file, opts), auth: true,
        timeoutMs: opts.timeoutMs ?? this.mediaTimeout() }),
    get: (id: string): Promise<Job> => this.json("GET", `/v1/jobs/${encodeURIComponent(id)}`, { auth: true }),
    list: async (): Promise<Job[]> => (await this.json<{ jobs: Job[] }>("GET", "/v1/jobs", { auth: true })).jobs,
    /** Poll until the job is done or failed. Resolves with the final job; does not throw on "failed". */
    wait: async (id: string, w: WaitOptions = {}): Promise<Job> => {
      const end = Date.now() + (w.timeoutMs ?? 30 * 60_000);
      for (;;) {
        const job = await this.jobs.get(id);
        if (job.status === "done" || job.status === "failed") return job;
        if (Date.now() >= end) throw new SigilError(408, `job ${id} still ${job.status} after waiting`);
        await new Promise((r) => setTimeout(r, w.intervalMs ?? 2000));
      }
    },
    /** Download a finished job's marked file (409 while pending, 422 if it failed). */
    result: (id: string, timeoutMs?: number): Promise<MarkFileResult> =>
      this.fetchFile("GET", `/v1/jobs/${encodeURIComponent(id)}/result`, undefined, timeoutMs ?? this.mediaTimeout()),
  };

  constructor(opts: SigilOptions = {}) {
    this.apiKey = opts.apiKey || undefined;
    this.baseUrl = (opts.baseUrl || DEFAULT_URL).replace(/\/+$/, "");
    const f = opts.fetch ?? globalThis.fetch;
    if (!f) throw new Error("no fetch available; pass `fetch` in SigilOptions (Node 18+ has it built in)");
    this.fetchImpl = f.bind(globalThis);
    this.timeoutMs = opts.timeoutMs ?? 30000;
  }

  /** Watermark + C2PA-sign + (if required) visibly label an image. Needs an API key. */
  markImage(file: FileInput, opts: MarkImageOptions): Promise<MarkImageResult> {
    const fd = this.markForm(file, opts, opts.filename ?? "image");
    if (opts.deepfake) fd.append("deepfake", "true");
    if (opts.monthlyUsers) fd.append("monthly_users", String(opts.monthlyUsers));
    if (opts.visibleLabel !== undefined && opts.visibleLabel !== "auto")
      fd.append("visible_label", String(opts.visibleLabel));
    if (opts.labelLang) fd.append("label_lang", opts.labelLang);
    if (opts.outputFormat) fd.append("output_format", opts.outputFormat);
    if (opts.composite) fd.append("composite", "true");
    return this.markFile("/v1/mark/image", fd, opts.timeoutMs);
  }

  /** Watermark frames + soundtrack, re-encode to H.264 MP4, C2PA-sign. Needs an API key. */
  markVideo(file: FileInput, opts: MarkVideoOptions): Promise<MarkFileResult> {
    return this.markFile("/v1/mark/video", this.videoForm(file, opts), opts.timeoutMs ?? this.mediaTimeout());
  }

  /** Watermark audio (WAV/FLAC/MP3/M4A out) and C2PA-sign it. Needs an API key. */
  markAudio(file: FileInput, opts: MarkAudioOptions): Promise<MarkFileResult> {
    return this.markFile("/v1/mark/audio", this.audioForm(file, opts), opts.timeoutMs ?? this.mediaTimeout());
  }

  /** Log a text fingerprint and optionally append a disclosure. Needs an API key. */
  markText(text: string, opts: MarkTextOptions): Promise<MarkTextResult> {
    const body = {
      text,
      provider: opts.provider,
      system: opts.system,
      system_version: opts.systemVersion ?? "",
      jurisdictions: juris(opts.jurisdictions),
      disclose: opts.disclose ?? false,
      label_lang: opts.labelLang ?? "en",
    };
    return this.json("POST", "/v1/mark/text", { body: JSON.stringify(body), auth: true,
      contentType: "application/json", timeoutMs: opts.timeoutMs });
  }

  /** Check a file (Blob/bytes) or a string of text. Public; a key raises the rate limit. */
  async verify(input: FileInput | string, opts: VerifyOptions = {}): Promise<VerifyReport> {
    const fd = new FormData();
    if (typeof input === "string") fd.append("text", input);
    else fd.append("file", toBlob(input), opts.filename ?? "file");
    fd.append("jurisdictions", juris(opts.jurisdictions));
    if (opts.deepfake) fd.append("deepfake", "true");
    if (opts.monthlyUsers) fd.append("monthly_users", String(opts.monthlyUsers));
    const res = await this.request("POST", "/v1/verify", { body: fd, auth: !!this.apiKey });
    const limit = res.headers.get("x-ratelimit-limit");
    const remaining = res.headers.get("x-ratelimit-remaining");
    if (limit !== null && remaining !== null) this.lastRateLimit = { limit: +limit, remaining: +remaining };
    return res.json();
  }

  /** Which controls apply. Public. */
  rules(q: RulesQuery = {}): Promise<RulesResult> {
    const p = new URLSearchParams({ modality: q.modality ?? "image", jurisdictions: juris(q.jurisdictions) });
    if (q.deepfake) p.set("deepfake", "true");
    if (q.monthlyUsers) p.set("monthly_users", String(q.monthlyUsers));
    return this.json("GET", `/v1/rules?${p}`);
  }

  /** Public provenance record for a content ID. */
  record(contentId: string): Promise<Record<string, unknown>> {
    return this.json("GET", `/v/${encodeURIComponent(contentId)}`);
  }

  /** Metered usage for your org. `period` is YYYY-MM (default: current month). */
  usage(period?: string): Promise<Usage> {
    return this.json("GET", "/v1/usage" + (period ? `?period=${encodeURIComponent(period)}` : ""), { auth: true });
  }

  /** Compliance evidence export (all marks + audit log) for your org. */
  evidence(): Promise<Record<string, unknown>> {
    return this.json("GET", "/v1/evidence", { auth: true });
  }

  private mediaTimeout(): number {
    return this.timeoutMs > 0 ? Math.max(this.timeoutMs, MEDIA_TIMEOUT_MS) : 0;
  }

  private markForm(file: FileInput, opts: MarkCommon, filename: string): FormData {
    const fd = new FormData();
    fd.append("file", toBlob(file), filename);
    fd.append("provider", opts.provider);
    fd.append("system", opts.system);
    if (opts.systemVersion) fd.append("system_version", opts.systemVersion);
    fd.append("jurisdictions", juris(opts.jurisdictions));
    return fd;
  }

  private videoForm(file: FileInput, opts: MarkVideoOptions): FormData {
    const fd = this.markForm(file, opts, opts.filename ?? "video");
    if (opts.deepfake) fd.append("deepfake", "true");
    if (opts.monthlyUsers) fd.append("monthly_users", String(opts.monthlyUsers));
    if (opts.visibleLabel !== undefined && opts.visibleLabel !== "auto")
      fd.append("visible_label", String(opts.visibleLabel));
    if (opts.labelLang) fd.append("label_lang", opts.labelLang);
    if (opts.composite) fd.append("composite", "true");
    return fd;
  }

  private audioForm(file: FileInput, opts: MarkAudioOptions): FormData {
    const fd = this.markForm(file, opts, opts.filename ?? "audio");
    if (opts.deepfake) fd.append("deepfake", "true");
    if (opts.monthlyUsers) fd.append("monthly_users", String(opts.monthlyUsers));
    if (opts.outputFormat) fd.append("output_format", opts.outputFormat);
    return fd;
  }

  private markFile(path: string, fd: FormData, timeoutMs?: number): Promise<MarkFileResult> {
    return this.fetchFile("POST", path, fd, timeoutMs);
  }

  private async fetchFile(method: string, path: string, fd?: FormData, timeoutMs?: number): Promise<MarkFileResult> {
    const res = await this.request(method, path, { body: fd, auth: true, timeoutMs });
    const rh = res.headers.get("x-sigil-receipt");
    if (!rh) throw new SigilError(res.status, "response is missing X-Sigil-Receipt");
    const receipt = decodeReceipt(rh);
    return {
      data: new Uint8Array(await res.arrayBuffer()),
      contentType: res.headers.get("content-type") ?? "application/octet-stream",
      contentId: res.headers.get("x-sigil-content-id") ?? receipt.content_id,
      receipt,
    };
  }

  private async json<T>(method: string, path: string, o: ReqOpts = {}): Promise<T> {
    return (await this.request(method, path, o)).json() as Promise<T>;
  }

  private async request(method: string, path: string, o: ReqOpts = {}): Promise<Response> {
    const headers: Record<string, string> = {};
    if (o.auth) {
      if (!this.apiKey) throw new SigilError(401, "this call needs an API key (new Sigil({ apiKey }))");
      headers.Authorization = `Bearer ${this.apiKey}`;
    }
    if (o.contentType) headers["Content-Type"] = o.contentType;
    const ms = o.timeoutMs ?? this.timeoutMs;
    const ctrl = ms > 0 ? new AbortController() : undefined;
    const timer = ctrl ? setTimeout(() => ctrl.abort(), ms) : undefined;
    try {
      const res = await this.fetchImpl(this.baseUrl + path, { method, headers, body: o.body, signal: ctrl?.signal });
      if (!res.ok) {
        let detail: unknown = res.statusText;
        try {
          const j = await res.json();
          detail = (j && typeof j === "object" && "detail" in j) ? (j as { detail: unknown }).detail : j;
        } catch { /* non-JSON error body */ }
        const ra = res.headers.get("retry-after");
        throw new SigilError(res.status, detail, ra !== null ? Number(ra) : undefined);
      }
      return res;
    } finally {
      if (timer) clearTimeout(timer);
    }
  }
}

interface ReqOpts {
  body?: BodyInit;
  auth?: boolean;
  contentType?: string;
  timeoutMs?: number;
}

export default Sigil;
