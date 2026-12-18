"""Robustness benchmark for the audio watermark (``sigil-audio-ss-v1``) on real speech and music.

Builds a corpus of real TTS speech with espeak-ng (several voices, languages and lengths) and adds any
audio files you pass with ``--clips`` (e.g. a folder of music or recorded voice), marks every clip with
several random content IDs, runs each marked file through a set of everyday transforms (codecs,
resampling, noise, trims, ...) and reports how often the right content ID comes back.

    python bench/audio_robustness.py                       # espeak-ng corpus, 4 IDs per clip
    python bench/audio_robustness.py --ids 8 --clips ~/music --json out.json
    python bench/audio_robustness.py --registry 1000       # verify like the server: ID is one of 1000 registered

Needs ffmpeg (with libmp3lame/libopus) and espeak-ng. Numbers in README "Honest limits" come from here.
"""
from __future__ import annotations

import argparse
import json
import random
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sigil import audio, speech  # noqa: E402
from sigil.core import PUBLIC_KEY  # noqa: E402

KEY = PUBLIC_KEY   # the shared public detection key every verifier uses

TEXT_EN = ("The quarterly report shows steady growth in every region. Our team shipped three new features, "
           "fixed dozens of bugs, and kept the service running through the busiest week of the year. "
           "Next month we will focus on reliability, faster support, and a cleaner onboarding flow for new users. "
           "Thank you all for the hard work, and please send your questions before Friday.")
TEXTS = {
    "en": TEXT_EN,
    "de": "Der Bericht zeigt ein stetiges Wachstum in allen Regionen. Unser Team hat drei neue Funktionen "
          "veröffentlicht und den Dienst auch in der geschäftigsten Woche des Jahres stabil gehalten.",
    "fr": "Le rapport montre une croissance régulière dans toutes les régions. Notre équipe a livré trois "
          "nouvelles fonctionnalités et a maintenu le service pendant la semaine la plus chargée de l'année.",
    "es": "El informe muestra un crecimiento constante en todas las regiones. Nuestro equipo lanzó tres "
          "funciones nuevas y mantuvo el servicio durante la semana más ocupada del año.",
    "ko": "이번 분기 보고서는 모든 지역에서 꾸준한 성장을 보여줍니다. 우리 팀은 세 가지 새로운 기능을 출시했습니다.",
    "hi": "तिमाही रिपोर्ट हर क्षेत्र में स्थिर वृद्धि दिखाती है। हमारी टीम ने तीन नई सुविधाएँ जारी कीं।",
}
# (name, espeak voice, words per minute, pitch 0-99, text key, seconds to keep)
VOICES = [
    ("en-m-6s", "en", 165, 50, "en", 6), ("en-f-12s", "en-us+f3", 175, 70, "en", 12),
    ("en-m-slow-20s", "en-gb", 140, 35, "en", 20), ("en-f-4s", "en-us+f2", 180, 75, "en", 4),
    ("de-8s", "de", 160, 50, "de", 8), ("fr-8s", "fr", 160, 55, "fr", 8), ("es-8s", "es", 165, 50, "es", 8),
    ("ko-6s", "ko", 160, 50, "ko", 6), ("hi-6s", "hi", 160, 50, "hi", 6),
]


def ff(*args, inp=None):
    r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *map(str, args)], input=inp, capture_output=True)
    if r.returncode:
        raise RuntimeError(r.stderr.decode(errors="replace")[-300:])
    return r.stdout


def tts_clip(voice, wpm, pitch, text, seconds, out: Path):
    raw = out.with_suffix(".raw.wav")
    subprocess.run(["espeak-ng", "-v", voice, "-s", str(wpm), "-p", str(pitch), "-w", str(raw), "--stdin"],
                   input=text.encode(), check=True, capture_output=True)
    # Loop the speech if the text is shorter than the target, then cut to length; 44.1 kHz stereo like a real upload.
    ff("-stream_loop", "3", "-i", raw, "-t", seconds, "-ar", 44100, "-ac", 2, out)
    raw.unlink()
    return out


def add_noise(src: Path, dst: Path, snr_db: float, seed: int):
    sr = audio.probe(src)["sample_rate"]
    x = audio._decode(src, sr, 1)[:, 0].astype(np.float64)
    active = audio_active_rms(x, sr)
    n = np.random.default_rng(seed).standard_normal(len(x)) * active / 10 ** (snr_db / 20)
    ff("-f", "f32le", "-ar", sr, "-ac", 1, "-i", "-", dst, inp=np.clip(x + n, -1, 1).astype(np.float32).tobytes())
    return dst


def audio_active_rms(x, sr):
    return speech._active_rms(x, sr)


# name -> fn(src, dst_dir, seed) -> path
def _enc(ext, *args):
    return lambda s, d, seed: Path(ff_out(s, d / f"o.{ext}", *args))


def ff_out(src, dst, *args):
    ff("-i", src, *args, dst)
    return dst


ATTACKS = {
    "none (FLAC)": lambda s, d, seed: s,
    "MP3 128k": _enc("mp3", "-c:a", "libmp3lame", "-b:a", "128k"),
    "MP3 64k": _enc("mp3", "-c:a", "libmp3lame", "-b:a", "64k"),
    "MP3 32k mono": _enc("mp3", "-c:a", "libmp3lame", "-b:a", "32k", "-ac", "1"),
    "AAC 96k": _enc("m4a", "-c:a", "aac", "-b:a", "96k"),
    "AAC 64k": _enc("m4a", "-c:a", "aac", "-b:a", "64k"),
    "Opus 32k": _enc("ogg", "-c:a", "libopus", "-b:a", "32k"),
    "Opus 16k (voice)": _enc("ogg", "-c:a", "libopus", "-b:a", "16k", "-application", "voip"),
    "phone 8k mu-law": _enc("wav", "-ar", "8000", "-ac", "1", "-c:a", "pcm_mulaw"),
    "low-pass 4k": _enc("flac", "-af", "lowpass=f=4000"),
    "volume -12 dB": _enc("flac", "-af", "volume=-12dB"),
    "trim 1.3 s off start": _enc("flac", "-ss", "1.3"),
    "noise 30 dB SNR": lambda s, d, seed: add_noise(s, d / "n30.flac", 30, seed),
    "noise 20 dB SNR": lambda s, d, seed: add_noise(s, d / "n20.flac", 20, seed),
    "MP3 128k -> AAC 96k": lambda s, d, seed: ff_out(ff_out(s, d / "a.mp3", "-b:a", "128k"), d / "b.m4a",
                                                     "-c:a", "aac", "-b:a", "96k"),
    "speed +2% (expected fail)": _enc("flac", "-af", "atempo=1.02"),
}


def mark(src: Path, dst: Path, cid: int):
    audio.embed_file(src, dst, cid, KEY, "FLAC")
    return dst


def wsr_db(clean: Path, marked: Path) -> float:
    """Watermark-to-signal ratio over the whole clip (dB, more negative = quieter mark)."""
    sr = audio.probe(clean)["sample_rate"]
    a = audio._decode(clean, sr, 1)[:, 0].astype(np.float64)
    b = audio._decode(marked, sr, 1)[:, 0].astype(np.float64)
    n = min(len(a), len(b))
    return float(10 * np.log10(np.sum((b[:n] - a[:n]) ** 2) / (np.sum(a[:n] ** 2) + 1e-12) + 1e-20))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--ids", type=int, default=4, help="random content IDs per clip")
    ap.add_argument("--clips", type=Path, help="folder of extra audio files (music, recorded voice, ...)")
    ap.add_argument("--no-tts", action="store_true", help="skip the espeak-ng corpus")
    ap.add_argument("--attacks", help="comma-separated subset of attack names")
    ap.add_argument("--voices", help="comma-separated subset of espeak-ng corpus clip names (e.g. en-f-12s)")
    ap.add_argument("--json", type=Path, help="write per-trial results here")
    ap.add_argument("--registry", type=int, default=0,
                    help="registry-aided decoding: the marked ID plus N-1 random decoy IDs are 'registered'")
    ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args(argv)
    rnd = random.Random(a.seed)
    attacks = {k: v for k, v in ATTACKS.items() if not a.attacks or k in a.attacks.split(",")}
    rows, t0 = [], time.time()
    decoys = [int(x) for x in np.random.default_rng(a.seed).integers(0, 2 ** 48, max(a.registry - 1, 0))]
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        corpus = []
        if not a.no_tts:
            if not speech.available():
                sys.exit("espeak-ng not installed (or pass --no-tts --clips DIR)")
            for name, voice, wpm, pitch, tk, sec in VOICES:
                if a.voices and name not in a.voices.split(","):
                    continue
                corpus.append((name, tts_clip(voice, wpm, pitch, TEXTS[tk], sec, tmp / f"{name}.flac")))
        if a.clips:
            for p in sorted(a.clips.iterdir()):
                if p.is_file() and audio.sniff(p.read_bytes()[:64]):
                    corpus.append((p.stem[:24], p))
        if not corpus:
            sys.exit("empty corpus")
        for name, clip in corpus:
            for _ in range(a.ids):
                cid = rnd.getrandbits(48)
                ids = np.array([cid, *decoys], np.uint64)
                known = (lambda ids=ids: ids) if a.registry else None
                d = tmp / f"{name}-{cid:x}"
                d.mkdir()
                m = mark(clip, d / "marked.flac", cid)
                w = wsr_db(clip, m)
                for an, fn in attacks.items():
                    try:
                        r = audio.detect_file(fn(m, d, rnd.getrandbits(32)), KEY, known)
                        ok, wrong = r["found"] and r["content_id"] == f"{cid:012x}", r["found"] and \
                            r["content_id"] != f"{cid:012x}"
                        rows.append(dict(clip=name, cid=f"{cid:012x}", attack=an, ok=ok, wrong=wrong,
                                         present=r["mark_present"], z=r["sync_z"], wsr=round(w, 1)))
                    except Exception as e:  # an attack that can't run on this clip is reported, not fatal
                        rows.append(dict(clip=name, cid=f"{cid:012x}", attack=an, ok=False, wrong=False, present=False,
                                         z=0.0, wsr=round(w, 1), error=str(e)[:120]))
                print(f"  {name} {cid:012x} wsr {w:.1f} dB  {sum(r['ok'] for r in rows[-len(attacks):])}"
                      f"/{len(attacks)}", file=sys.stderr)
    # report: attack x clip success counts
    clips = list(dict.fromkeys(r["clip"] for r in rows))
    print(f"\n{'attack':28}" + "".join(f"{c[:12]:>13}" for c in clips) + f"{'total':>10}")
    for an in attacks:
        line = f"{an:28}"
        tot = [0, 0]
        for c in clips:
            rs = [r for r in rows if r["attack"] == an and r["clip"] == c]
            k = sum(r["ok"] for r in rs)
            tot[0] += k
            tot[1] += len(rs)
            line += f"{f'{k}/{len(rs)}':>13}"
        print(line + f"{f'{tot[0]}/{tot[1]}':>10}")
    wrong = [r for r in rows if r["wrong"]]
    errs = [r for r in rows if r.get("error")]
    wsrs = sorted({(r["clip"], r["wsr"]) for r in rows})
    unread = sum(r["present"] and not r["ok"] and not r["wrong"] for r in rows)
    print(f"\nright IDs: {sum(r['ok'] for r in rows)}/{len(rows)}   mark seen but ID unreadable: {unread}")
    print(f"wrong content IDs: {len(wrong)}   attack errors: {len(errs)}   "
          f"watermark/signal: {min(w for _, w in wsrs):.1f} to {max(w for _, w in wsrs):.1f} dB   "
          f"{time.time() - t0:.0f} s")
    if a.json:
        a.json.write_text(json.dumps(rows, indent=1))
    return rows


if __name__ == "__main__":
    main()
