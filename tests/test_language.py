"""Language-change check: English speech with a Spanish part in the middle.
(Windows only has English voices here, so an English voice reads Spanish text.)"""

import sys
import time
import wave
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from videoqa import audio_core, audio_checks as ac  # noqa: E402

SR = 16000
ASSETS = Path(__file__).resolve().parent / "assets"


def wav(n):
    with wave.open(str(ASSETS / f"{n}.wav")) as w:
        return np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768


gap = np.zeros(SR // 2, np.float32)
english = ["male1", "female1", "male2", "female2", "female3"]
parts, spanish_at = [], None
t = 0.0
for i, n in enumerate(english * 3):  # ~75 s of English
    if i == 7:
        spanish_at = t
        parts += [wav("spanish1"), gap]
        t += wav("spanish1").size / SR + 0.5
    parts += [wav(n), gap]
    t += wav(n).size / SR + 0.5
x = np.concatenate(parts)
spanish_end = spanish_at + wav("spanish1").size / SR
ad = audio_core.build_audio_data(x)
t0 = time.time()
found, main = ac.check_language(ad, lambda m: None)
print(f"audio {x.size / SR:.0f}s, Spanish planted at {spanish_at:.1f}-{spanish_end:.1f}s, check took {time.time() - t0:.1f}s")
print("main language:", main)
for d in found:
    print("  ", d.time_label(), d.message, round(d.confidence, 2))
ok = main == "English" and any(d.start < spanish_end and (d.end or d.start) > spanish_at and "Spanish" in d.message
                                for d in found) and len(found) == 1
print("real AI found the Spanish part" if ok else "real AI did not hear Spanish (expected: English voice reading Spanish)")


# --- The real AI hears an English voice reading Spanish as accented English, so also test the
# --- two-pass logic with a stand-in AI that says "Spanish" for the planted part.
class FakeAI:
    calls = 0

    def detect_language(self, audio):
        FakeAI.calls += 1
        start = (audio.__array_interface__["data"][0] - ad.x.__array_interface__["data"][0]) / 4 / SR
        end = start + audio.size / SR
        share = max(0.0, min(end, spanish_end) - max(start, spanish_at)) / (end - start)
        if share > 0.5:
            return "es", 0.9, [("es", 0.9), ("en", 0.1)]
        if share > 0.1:
            return "en", 0.6, [("en", 0.6), ("es", 0.4)]
        return "en", 0.99, [("en", 0.99), ("es", 0.01)]


ac._WHISPER = FakeAI()
found, main = ac.check_language(ad, lambda m: None)
print(f"stand-in AI: {FakeAI.calls} listens (old method needed {len(ac.speech_chunks(ad.speech))})")
for d in found:
    print("  ", d.time_label(), d.message)
ok2 = main == "English" and len(found) == 1 and abs(found[0].start - spanish_at) < 2 and abs(found[0].end - spanish_end) < 2
print("LOGIC OK" if ok2 else "LOGIC FAILED")
