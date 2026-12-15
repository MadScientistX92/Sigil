"""Audio watermark on real TTS speech (espeak-ng) + the soft-decision decoder.

The other audio tests use synthetic signals; these use real synthesized speech, which has pauses, sharp
onsets and formant structure that codecs treat differently. Corpus-level numbers come from
``bench/audio_robustness.py``. Skipped without ffmpeg (all) / espeak-ng (speech tests)."""
import subprocess

import numpy as np
import pytest

from sigil import audio, speech
from sigil.core import PUBLIC_KEY
from sigil.watermark import _crc16

pytestmark = pytest.mark.skipif(not audio.available(), reason="ffmpeg/ffprobe not installed")
needs_tts = pytest.mark.skipif(not speech.available(), reason="espeak-ng not installed")

TEXT = ("The quarterly report shows steady growth in every region. Our team shipped three new features, "
        "fixed dozens of bugs, and kept the service running through the busiest week of the year.")
CIDS = [0x1A2B3C4D5E6F, 0x00F00DFACADE]


def _ff(*args):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *map(str, args)], check=True)


@pytest.fixture(scope="module")
def speech_clip(tmp_path_factory):
    d = tmp_path_factory.mktemp("tts")
    raw = d / "raw.wav"
    subprocess.run(["espeak-ng", "-v", "en-us+f3", "-s", "175", "-w", str(raw), "--stdin"],
                   input=TEXT.encode(), check=True, capture_output=True)
    clip = d / "speech.flac"
    _ff("-stream_loop", "2", "-i", raw, "-t", "10", "-ar", 44100, "-ac", 2, clip)
    return clip


@pytest.fixture(scope="module")
def marked_speech(speech_clip, tmp_path_factory):
    d = tmp_path_factory.mktemp("marked")
    out = {}
    for cid in CIDS:
        out[cid] = d / f"{cid:x}.flac"
        audio.embed_file(speech_clip, out[cid], cid, PUBLIC_KEY, "FLAC")
    return out


ATTACKS = {
    "mp3_64k": ("mp3", ["-c:a", "libmp3lame", "-b:a", "64k"]),
    "aac_96k": ("m4a", ["-c:a", "aac", "-b:a", "96k"]),
    "opus_32k": ("ogg", ["-c:a", "libopus", "-b:a", "32k"]),
    "phone_8k_mulaw": ("wav", ["-ar", "8000", "-ac", "1", "-c:a", "pcm_mulaw"]),
    "mp3_32k_mono": ("mp3", ["-c:a", "libmp3lame", "-b:a", "32k", "-ac", "1"]),
}


@needs_tts
@pytest.mark.parametrize("attack", list(ATTACKS))
@pytest.mark.parametrize("cid", CIDS)
def test_real_speech_survives(marked_speech, tmp_path, attack, cid):
    ext, args = ATTACKS[attack]
    out = tmp_path / f"a.{ext}"
    _ff("-i", marked_speech[cid], *args, out)
    r = audio.detect_file(out, PUBLIC_KEY)
    assert r["found"] and r["content_id"] == f"{cid:012x}", r


@needs_tts
@pytest.mark.parametrize("attack", ["none", "mp3_32k_mono", "opus_32k"])
def test_unmarked_real_speech_not_found(speech_clip, tmp_path, attack):
    src = speech_clip
    if attack != "none":
        ext, args = ATTACKS[attack]
        src = tmp_path / f"a.{ext}"
        _ff("-i", speech_clip, *args, src)
    r = audio.detect_file(src, PUBLIC_KEY)
    assert not r["found"] and r["sync_z"] < audio.Z_MIN, r


# ---------- soft-decision decoder (unit level, no audio needed) ----------
def _codeword(cid):
    crc = _crc16(cid.to_bytes(6, "big"))
    return np.array([int(c) for c in format(cid, "048b") + format(crc, "016b")])


def _soft(cid, errors, rng, strong=2.0, weak=0.3):
    """Soft values for ``cid``: every bit at +-strong, except ``errors`` (index -> soft) placed wrong but weak."""
    bits = _codeword(cid)
    soft = (2 * bits - 1) * (strong + 0.1 * rng.random(64))
    for i in errors:
        soft[i] = -(2 * bits[i] - 1) * weak
    return soft


def test_wide_decode_recovers_three_weak_errors():
    rng = np.random.default_rng(0)
    cid = 0x123456789ABC
    soft = _soft(cid, [3, 30, 50], rng)
    assert audio._chase(soft) is None or audio._chase(soft)[0] != cid   # the narrow search may not suffice
    hit = audio._chase_wide(soft, sigma=1.0)
    assert hit == (cid, 3)


def test_wide_decode_rejects_when_errors_carry_evidence():
    rng = np.random.default_rng(1)
    cid = 0x0BADC0FFEE00
    soft = _soft(cid, [5, 17, 40], rng, weak=1.6)          # 4.8 sigma of evidence against the true word
    assert audio._chase_wide(soft, sigma=1.0) is None


def test_wide_decode_rejects_ambiguous_neighbours():
    """If two CRC-valid words are about equally likely, refuse rather than pick one."""
    rng = np.random.default_rng(2)
    cid = 0x2468ACE13579
    # find a valid neighbour 4 bits away, then put the received word halfway between them
    base = _codeword(cid)
    word = int("".join(map(str, base)), 2)
    from itertools import combinations
    other = next(f for f in combinations(range(64), 4)
                 if (lambda w: _crc16((w >> 16).to_bytes(6, "big")) == w & 0xFFFF)(
                     word ^ sum(1 << (63 - i) for i in f)))
    soft = (2 * base - 1) * 2.0 + 0.01 * rng.random(64)
    for i in other[:2]:
        soft[i] = -(2 * base[i] - 1) * 0.2        # two bits leaning to the neighbour
    for i in other[2:]:
        soft[i] = (2 * base[i] - 1) * 0.2         # two bits leaning (weakly) to the true word
    # flipping other[:2] gives cid (pen 0.4); flipping other[2:] gives the neighbour (pen 0.4): a tie
    assert audio._chase_wide(soft, sigma=1.0) is None


def test_wide_search_needs_strong_sync_so_noise_stays_clean():
    rng = np.random.default_rng(3)
    for _ in range(30):
        r = audio.detect_pcm(rng.standard_normal(audio.FS * 8) * 0.1, PUBLIC_KEY)
        assert not r["found"] and r["sync_z"] < audio.Z_WIDE


@needs_tts
def test_bench_script_smoke(capsys):
    import importlib.util
    from pathlib import Path
    path = Path(__file__).resolve().parents[1] / "bench" / "audio_robustness.py"
    spec = importlib.util.spec_from_file_location("audio_robustness", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    rows = mod.main(["--ids", "1", "--voices", "en-f-12s", "--attacks", "MP3 64k,volume -12 dB"])
    assert len(rows) == 2 and all(r["ok"] for r in rows)
    assert "wrong content IDs: 0" in capsys.readouterr().out
