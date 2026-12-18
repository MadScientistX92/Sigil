# Progress log

Engineering log for Sigil. Read this first when resuming work, and update it at the end of every run.

## Shipped
- **v0.1.0 (2026-11-01)**: policy engine (EU, California, India, Korea; 7 rules, versioned ruleset), keyed DWT-DCT
  image watermark (~42 dB PSNR; survives JPEG down to q50, WebP, brightness shifts), C2PA signing and reading
  (c2pa-python), registry + audit log + evidence export, text MinHash fingerprints, visible labels in 8 languages,
  FastAPI service, public `/verify` page, CLI, Dockerfile, 11 passing tests
- **2026-11-05**: pushed to GitHub, Apache-2.0 license added
- **2026-11-10**: API keys stored hashed in the DB (`/v1/keys` create/list/revoke, `sigil keys` CLI, admin
  token bootstrap), per-IP / per-key token-bucket rate limit on `/v1/verify` (429 + Retry-After), monthly usage
  metering per org (`/v1/usage`). Fixed `pip install` (setuptools found two top-level packages, `sigil` and `site`).
  18 passing tests
- **2026-11-13**: JS/TS SDK in `sdk/js` (`@sigil-ai/sdk`, zero deps, fetch-based: Node 18+, Next.js Node/Edge,
  browsers). Covers mark image/text, verify (file or text), rules, record, usage, evidence, keys; typed
  `SigilError` with `retryAfter` on 429. Unit tests (fake fetch) + end-to-end test against a live uvicorn, both
  driven from `pytest` (`tests/test_js_sdk.py`, skipped without node/tsc). `"private": true` so it can't be
  published by accident. 20 passing tests
- **2026-11-13**: ruleset 2026-11-13. California SB 1000 (signed Sept 2026, effective immediately) removed SB 942's 1M monthly-user threshold and replaced the AI detection tool with a disclosure verification tool; `ca.sb942` updated, threshold test flipped, README and site table updated. Sources: Covington (Inside Privacy, 2026-10-06), WilmerHale (2026-10-05). Bill text not read yet; penalty and operative date unchanged pending a check. EU, India, Korea: no rule changes found.
- **2026-11-16**: ruleset 2026-11-16. Read SB 1000's chaptered text (Ch. 861, Stats. 2026, signed 2026-09-30, urgency statute): it also removed the requirement to offer a manifest (visible) disclosure, so `visible_label` is no longer a California control (California images were getting a visible label by default). `ca.sb942` summary now lists the full latent-disclosure contents, the verification-tool requirements (third-party tool allowed) and the licensee notice-and-cure process; penalty and Aug 2 2026 date confirmed. New test `test_ca_no_visible_label_after_sb1000`; README and site updated. Sources: SB 1000 text on Digital Democracy (CalMatters), MoFo (2026-10-01). EU, India, Korea: no rule changes found (EU Art. 50 unchanged by the AI omnibus per secondary sources; Code of Practice final status unconfirmed).
- **2026-11-17**: crop- and rescale-tolerant image watermark `sigil-dctqim-v2` (now used for all new marks).
  Dithered QIM on each 8x8 block's (1,1) DCT coefficient in the pixel domain, bits laid out in a periodic 8x16-block
  tile (64 payload + 64 keyed sync cells). Detector re-finds the 8-px grid from the QIM lattice (no key needed),
  resolves the tile phase from the sync cells, and searches scale 0.5x-2x (coarse local-alignment pass on a central
  window, then a fine pass). Survives crop, 0.5x-2x rescale, crop + rescale + JPEG 70, JPEG 50, WebP, brightness;
  ~42 dB PSNR. v1 kept as a detection fallback so old marks still verify. Not covered: rotation, flips,
  aspect-changing resizes, crops under ~160 px. Verify on a resized image now costs ~0.1-0.4 s. 18 new tests in
  `tests/test_watermark.py`. 39 passing tests
- **2026-11-20**: video marking `sigil-video-v1` (first slice of Next #4). `sigil/video.py` streams frames through
  ffmpeg pipes, applies the v2 image watermark (and the visible label when a rule needs it) to every frame,
  re-encodes to H.264 MP4 at CRF 18 (audio copied, AAC fallback) and core signs a C2PA manifest into the MP4.
  Detector reads up to 6 keyframes then up to 6 evenly spaced frames and votes on the content id (stops at 2
  agreeing frames). `POST /v1/mark/video`, `/v1/verify` sniffs video uploads, CLI `mark`/`check` take videos,
  metering `mark.video` / `verify.video`, ffmpeg added to the Dockerfile. Survives metadata strip, H.264 CRF 23,
  VP9 ~1 Mbps, trim, moderate crop; patchy at CRF 28 / 0.75x downscale; fails CRF 32 and 0.5x (README Honest
  limits). 10 new tests in `tests/test_video.py` (skipped without ffmpeg). 49 passing tests
- **2026-11-23**: ruleset 2026-11-23. EU `eu.art50.2`: clarified that the Digital Omnibus on AI (Regulation (EU) 2026/1744, in force 2026-07-27) gives the 2026-12-02 grace date only to generative systems placed on the market before 2026-08-02 (later systems: from 2026-08-02); summary now reflects the final Code of Practice (published 2026-06-10, adequate 2026-07-08/09: at least two machine-readable techniques) and the 2027-02-02 detector-interoperability date. Replaced the stale pre-drafting EC FAQ source on all three EU rules with EUR-Lex, the Code page, Paul Weiss (2026-08-04), Reed Smith (2026-07-28) and Gibson Dunn (2026-05-27). Dates, controls and penalties unchanged. Open conflict (not acted on): DLA Piper's timetable table says 2 Dec 2027 for pre-Aug systems while its body text and the other firms say 2 Dec 2026; Omnibus body text not yet read on EUR-Lex. California, India (MeitY 2026-10-08 labelling advisory to social media intermediaries is non-binding, no rule change), Korea: no rule changes found. New outside scope: Pennsylvania Act 99 of 2026 (AI deceptive ads disclosure, signed 2026-10-22, effective ~2026-12-21, advertisers only). 49 passing tests
- **2026-11-24**: audio watermark `sigil-audio-ss-v1` (Next #4, audio part). Built in-house (numpy/scipy DSP,
  `sigil/audio.py`) instead of AudioSeal: AudioSeal needs torch plus a model download, which would bloat the
  image several GB; revisit if real-world robustness falls short. Keyed spread-spectrum chips in a 16 kHz mono
  domain, 96 slots x 16 ms (64 payload + 32 sync, 1.54 s period), shaped to the host's STFT magnitude at 0.12x
  (300 Hz-6 kHz), resampled to the file rate and added to all channels. Detector whitens, folds modulo the
  period, finds phase by FFT correlation with the sync template (z >= 7 gate), reads 64 bits with Chase
  decoding (<= 2 weak-bit flips) + CRC-16. `Sigil.mark_audio` / `verify_audio` with signed C2PA for
  WAV/FLAC/MP3/M4A (other inputs come back as WAV), `POST /v1/mark/audio`, `/v1/verify` sniffs audio (before
  video, so M4A isn't treated as video), CLI `mark`/`check`, metering `mark.audio` / `verify.audio`, `/verify`
  page now accepts audio and video files. Deepfake audio: receipt says an audible disclosure is still needed.
  `scipy` added as a dependency. Survives MP3 64k+, AAC 96k, Opus 64k, resample to 8 kHz, mono, volume, 4 kHz
  low-pass, trim; fails speed change, <~4 s clips, 30 dB noise on short clips (README Honest limits). ~0.7 s to
  mark 2 min of 48 kHz stereo. 34 new tests in `tests/test_audio.py` (skipped without ffmpeg). 83 passing tests
- **2026-11-27**: video soundtrack watermark `sigil-video-v2` (Next #4 slice). `video.embed_file` now marks the
  first audio track with `sigil-audio-ss-v1` (same content id as the frames, re-encoded to AAC 192k); tracks under
  3 s or silent are copied unmarked (`audio_marked: False`). `video.detect_file` reads frames and soundtrack and
  reports `found_in` (`frames` / `audio`) plus the audio result; when they disagree, the CRC-checked audio id wins
  over a single stray frame, frames win when >= 2 agree. A soundtrack ripped from a marked video verifies via
  `/v1/verify` as audio. Measured: CRF 32 + 0.5x downscale + AAC 96k (frame mark gone) still caught via audio on
  12 s clips 12/12, on 8 s clips ~9/12 (two lossy AAC passes). README video section, API table and Honest limits
  updated. 7 new tests in `tests/test_video_audio.py`. 90 passing tests
- **2026-11-30**: ruleset 2026-11-30. Korea `kr.aibasic.31` / `kr.aibasic.31.deepfake`: corrected the penalty text. Per Shin & Kim (2026-02-11) and Cooley (2026-01-27), Art. 43(1) fines (up to KRW 30M) cover the advance user notice, the domestic representative and ignored corrective orders; labeling failures (Art. 31(2)/(3)) get a corrective order first (Art. 40(3)). The one-year fine deferral is MSIT policy, not statute; a 2026-11-25 study-group meeting discussed extending it, no decision (TechTimes 2026-11-25), so `grace_until` stays 2027-01-22. Added the two law-firm sources; site table updated. Dates and controls unchanged. EU (pre-Aug-2026 systems' Art. 50(2) grace ends 2026-12-02), California, India (no new binding rule; 2026-10-08 advisory already noted): no rule changes found. 90 passing tests
- **2026-12-01**: `markVideo` / `markAudio` in the JS SDK (Next #4 slice). Shared multipart helper for all mark
  calls; per-call `timeoutMs` on every mark call, media calls default to at least 5 min (`MEDIA_TIMEOUT_MS`) since
  the server re-encodes the file; `MarkVideoOptions` / `MarkAudioOptions` / `AudioFormat` types,
  `watermark.found_in` typed on verify reports. 4 new unit tests, new `test/e2e_media.mjs` (mark + verify a WAV->FLAC
  deepfake voice and an MP4 against a live server, metering, 401/422) driven by
  `tests/test_js_sdk.py::test_js_sdk_media_end_to_end` (skipped without ffmpeg). SDK README + main README updated.
  Also investigated audio speed-change tolerance (not shipped, see Next #4). 91 passing tests
- **2026-12-04**: background jobs for big video/audio clips (Next #4 slice). `sigil/jobs.py`: SQLite-backed job
  table (own connection, same DB) + in-process thread pool (`SIGIL_JOB_WORKERS`, default 1). `POST
  /v1/jobs/mark/video|audio` (same fields as the sync routes) streams the upload to `<data>/jobs/<id>/in` (up to
  `SIGIL_JOB_MAX_MB`, default 200; sync routes stay at 25 MB) and returns `202` + `Location`; `GET /v1/jobs/{id}`
  (status, receipt when done, error when failed), `GET /v1/jobs/{id}/result` (file + receipt headers; 409 pending,
  422 failed), `GET /v1/jobs`. Org-scoped (other orgs get 404). Bad input fails the job, not the request. Metered
  as `mark.video` / `mark.audio` on success only; `job.submit` / `job.done` / `job.failed` audit events. Restart
  re-queues interrupted jobs (max 2 runs). Finished jobs and files deleted after `SIGIL_JOB_TTL_HOURS` (24).
  JS SDK: `sigil.jobs.submitVideo/submitAudio/get/list/wait/result`, `Job` type. 9 new tests in
  `tests/test_jobs.py`, 2 SDK unit tests, job round trip added to `test/e2e_media.mjs`. README + SDK README +
  Honest limits updated (single-instance, in-memory marking, no webhooks). Note: `test_video_audio.py::
  test_audio_mark_survives_when_frames_do_not` failed once in 3 full runs this session (passed 6/6 alone and in
  the next 2 full runs). It uses a random content id on a 12 s clip after CRF 32 + 0.5x + AAC 96k, so the audio
  mark likely isn't 100% on that attack; worth measuring over many ids. Left as is.
  No TTS engine in the build box, so the audible-disclosure slice was skipped this run. 100 passing tests
- **2026-12-08**: audible disclosure for audio (Next #4 slice). New `sigil/speech.py`: spoken "generated by AI"
  notice synthesized locally with `espeak-ng` (subprocess, text on stdin, no SSML) in the 8 label languages (en, de,
  fr, es, it, ko, hi, ja; Japanese text in kana since espeak-ng skips kanji), level-matched to the host's active RMS
  (peak-capped, floor for silent hosts), 0.1 s lead-in + 0.4 s gap, prepended before watermarking so the mark covers
  the notice and still verifies when the notice is cut off. `mark_audio` reuses `visible_label` (None = rules decide:
  EU/India/Korea deepfakes) + `label_lang`; new `MarkOptions.disclosure_text` (custom wording, max 200 chars).
  Without espeak-ng: auto falls back to the receipt note, explicit true raises (API 501, checked before upload so
  jobs can't fail on it). API `audible_disclosure` / `label_lang` / `disclosure_text` on `/v1/mark/audio` and
  `/v1/jobs/mark/audio`; CLI `--lang`, `--disclosure-text` (`--label` now covers audio); JS SDK
  `audibleDisclosure` / `labelLang` / `disclosureText`; espeak-ng in the Dockerfile. Behaviour change: deepfake audio
  for EU/IN/KR now gets the notice by default; `test_mark_audio_roundtrip` now pins `visible_label=False` to keep its
  missing-disclosure assertion, `test_audio_job_roundtrip` checks the notice was applied through the job, the SDK
  e2e voice call passes `audibleDisclosure: false`. README audio section, API table and Honest limits updated
  (synthetic voice, hi/ko/ja unreviewed, start-only, shifts timeline ~4-4.7 s, can be cut off). 15 new tests in
  `tests/test_speech.py` + 1 SDK unit test. 116 passing tests
- **2026-12-11**: repeated spoken notices + notice timeline in the receipt (Next #4 slice). `speech.with_notices`
  puts the notice at the start and, with `disclosure_repeat` (seconds, min 30), again about every N s of the
  original clip, at the quietest 20 ms frame within +/- min(5 s, N/4) of each mark, never in the last 10 s (0.4 s
  gap either side, 10 ms fades at the cut). New receipt field `audible_disclosure` (only when a notice was added):
  `lang`, `text`, `speech_seconds`, `added_seconds`, `notices[{at, start, duration}]`; original time `t` maps to
  `t + sum(duration for at <= t)` (ms rounding; lossy encoders add their priming delay). `audio.embed_file` takes an
  `edit(pcm, sr) -> (pcm, meta)` hook (old `prefix` kept). API `disclosure_repeat` on `/v1/mark/audio` and
  `/v1/jobs/mark/audio` (422 on < 30 / non-numbers, checked before upload), CLI `--disclosure-repeat`, JS SDK
  `disclosureRepeat` + `AudibleDisclosure` / `DisclosureNotice` types. README audio section, API table, Honest limits
  and SDK README updated. 6 new tests in `tests/test_speech.py` + SDK unit assertions. Build box note: espeak-ng is not
  preinstalled; `apt-get update && apt-get install -y espeak-ng` works (else the 13 TTS tests skip). 122 passing tests

- **2026-12-15**: real-speech robustness run + soft-decision audio decoder (Next #4 slice). New
  `bench/audio_robustness.py`: builds an espeak-ng TTS corpus (9 clips, 4-20 s, en/de/fr/es/ko/hi, 44.1 kHz stereo),
  takes extra files with `--clips DIR` (music, recorded voice), marks each with N random IDs under the public key,
  runs 16 transforms (MP3/AAC/Opus at several bitrates, 8 kHz mu-law, low-pass, volume, trim, 20/30 dB noise,
  MP3->AAC, speed +2%) and prints success per attack x clip, wrong IDs and watermark/signal ratio. First run showed
  real speech is weaker than the synthetic numbers (6 s clips failed Opus 32k and 30 dB noise; most failures had a
  strong sync peak, z 8-16, but 3-7 payload bit errors: CRC-16 only, no ECC). Fix is detector-only (scheme
  unchanged, all existing marks benefit): when the narrow Chase fails and sync z >= 8 (unmarked audio peaks ~5;
  gate stays 7), `_chase_wide` tries up to 3 flips among the 16 weakest bits, keeps the CRC-valid word with the
  least flipped evidence (in units of a noise sigma from misaligned-chip slot sums), and only accepts it if that is
  <= 4 sigma and the runner-up is >= 1 sigma worse. Result flagged `soft_decode: true`, confidence x0.8. Same seed,
  old vs new decoder: 430 -> 470 of 576 (Opus 32k 21->31/36, MP3 32k mono 23->30, 30 dB noise 27->33, AAC 64k
  28->32, phone 30->33), 0 wrong IDs, 0 false positives. Tried and dropped: down-weighting quiet STFT bins/frames
  (helps noise, hurts codecs). Wrong-ID risk: 2 of 336 on a harsher cached set (true word outside the search list,
  so no acceptance rule can catch it), ~0.13% in simulation at per-bit SNR 2 (margin rule halved it); mark presence
  is still right and a wrong 48-bit ID practically never hits a real record. README Honest limits now carries the
  real-speech numbers. 18 new tests in `tests/test_audio_speech_corpus.py` (real-speech survival x5 codecs x2 IDs,
  unmarked speech, decoder unit tests incl. ambiguity rejection, bench smoke). The 12-04 flaky soundtrack test
  passed 6/6 alone after this. 140 passing tests
- **2026-12-18**: registry-aided audio decoding + "mark present, ID unreadable" (Next #4 slice). When the audio ID has
  bit errors, `audio._match_known` correlates the 64 soft bits with the codeword of every audio/video ID in the registry
  (`Registry.audio_ids`, cached, reads only new rows) and takes the best one if a Chernoff bound on a chance match,
  times 3 phases x registry size, is <= 1e-6 and no other ID scores within 1 sigma. Tried before the 1-2 bit flips and the wide
  soft search, so it also replaces their wrong-ID risk when the mark is ours; error-free decodes never touch the registry. Wired through
  `verify_audio` / `verify_video` (soundtrack); result flag `registry_match`. New `mark_present` on audio/video results: true
  with `found: false` when sync z >= 8 but no ID decodes; report says AI-generated with its own verdict, layer
  "detected, ID unreadable" (does not pass the watermark control). Scheme unchanged, so existing marks benefit. `bench/audio_robustness.py
  --registry N`: 445/576 standalone -> 521 (1k IDs) / 515 (100k IDs), wrong IDs 1 -> 0. Note: the 12-15 code also scores 445, not 470, in
  this build box (checked side by side), so the difference is the environment (cause not traced; compare only within
  one run). A plain normal-tail threshold was too strict at 100k IDs (456/576), hence the Chernoff bound. ~1,900 unmarked / wrong-key
  signals: max z 5.9. JS types, READMEs, Honest limits updated. 11 new tests in `tests/test_audio_registry.py`;
  one stub in `test_video_audio.py` takes the new optional argument (assertions unchanged). 151 passing tests

## Next (in priority order)
1. Hosted public detector (free tier on Fly.io, Render or Hugging Face Spaces) so `/verify` has a public URL
2. Production C2PA signing certificate from a C2PA-trusted CA (dev cert shows as "untrusted")
3. Publish the JS SDK to npm: needs Maddy's npm account and a decision on the package name/scope
   (`@sigil-ai/sdk` is a placeholder); then drop `"private": true` in `sdk/js/package.json`
4. Audio/video follow-ups: listening test of the audio mark (needs human ears); robustness on music and recorded
   human voice (TTS speech done 2026-12-15: run `bench/audio_robustness.py --clips DIR` once there are licensed clips);
   audio scheme v2 with real ECC (e.g. a BCH/convolutional code over the 64 slots, or more payload repeats) for short
   (<8 s) clips checked without the registry (registry-aided decoding and 'mark present, ID unreadable' shipped
   2026-12-18; the same registry matching could be tried for the image/video frame mark); spoken-notice follow-ups (native-speaker check of the
   hi/ko/ja/other espeak voices or a better offline TTS; repeat + receipt timeline shipped 2026-12-11); speed/pitch tolerance
   (2026-12-01 finding: estimating the speed factor from the whitened signal's autocorrelation at the ~1.5 s mark
   period does NOT work: host self-similarity (repeated notes, pitch) outranks the mark's peak, true lag ranked
   100s-1000s on music, ~30 on speech; a brute-force template search needs ~4e-5 steps, i.e. thousands of
   candidates. Likely needs a scheme change: a coarse, low-rate keyed pilot (long slots) that tolerates ~0.5%
   scale error for a coarse search, then the fine fold; or accept pitch-preserving tempo changes are out of scope);
   stronger video mark for re-encodes (embed at lower spatial frequency or spread the payload over several
   frames and soft-combine, which needs a per-frame-consistent scheme because QIM soft values don't average);
   background-job follow-ups: completion webhooks (needs SSRF-safe outbound HTTP), streaming the job file
   through marking instead of loading it into memory, a shared queue/store for multi-instance hosting
5. Billing (Stripe metered, reads the `usage` table); needs Maddy's Stripe account
6. Follow-ups to keys/metering: shared rate-limit store (Redis) for multi-instance hosting; per-plan quotas
7. Watermark follow-ups: rotation / aspect-change tolerance (estimate the tile lattice from its autocorrelation
   instead of a 1-D scale search); skip the slow v1 fallback on very large images once v1 marks age out

Priorities 4-7 wait for design-partner feedback. Build what paying users ask for first.

## Decisions
- One shared public detection key, so any verifier can find Sigil marks. Per-org private keys come with the Growth plan
- Text: fingerprint + disclosure only. Customers turn on their model provider's text watermark for the robust layer
- Open core: CLI, SDK and rules engine are Apache-2.0. The hosted API, branded detector and evidence store are paid
