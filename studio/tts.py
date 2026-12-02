"""Local TTS for Audio Overview. Tests inject a runner; never call edge-tts."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Callable

# Optional override, e.g. a local Piper command: `piper --model ... --output_file {output}`.
TTS_COMMAND_ENV = "STUDIO_TTS_COMMAND"


class TtsError(Exception):
    pass


def detect_tts_backend() -> str | None:
    command = (os.environ.get(TTS_COMMAND_ENV) or "").strip()
    if command:
        return "command"
    if shutil.which("say"):
        return "say"
    return None


def tts_needed_message() -> str:
    return (
        "Audio script was saved, but no local TTS backend was found. "
        "On the Mac Studio host install nothing extra if the `say` CLI is available, "
        "or set STUDIO_TTS_COMMAND to a local synthesizer that writes {output} and "
        "reads the prompt on stdin. Do not use paid or network TTS APIs."
    )


def _say_voice_for(host_id: str) -> list[str]:
    # Samantha / Alex are default English macOS voices when present; `say` ignores unknown -v.
    voice = "Samantha" if host_id == "A" else "Alex"
    return ["-v", voice]


def audio_format(data: bytes) -> tuple[str, str]:
    """Return (extension, mime) from synthesized audio magic bytes."""
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return "wav", "audio/wav"
    if len(data) >= 12 and data[:4] == b"FORM" and data[8:12] in {b"AIFF", b"AIFC"}:
        return "aiff", "audio/aiff"
    if data[:4] == b"caff":
        return "caf", "audio/x-caf"
    return "wav", "audio/wav"


def _run_say(text: str, output: Path) -> None:
    cmd = ["say", "-o", str(output), "--", text]
    trial = ["say", "-o", str(output), "--data-format=LEI16@22050", "--", text]
    result = subprocess.run(trial, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise TtsError(result.stderr.strip() or "say failed")


def _run_command(text: str, output: Path) -> None:
    template = os.environ.get(TTS_COMMAND_ENV) or ""
    command = template.format(output=str(output))
    result = subprocess.run(
        command,
        shell=True,
        input=text,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0 or not output.is_file():
        raise TtsError(result.stderr.strip() or "TTS command failed")


TtsRunner = Callable[[str, Path], None]


def script_to_speech_text(script: dict[str, Any]) -> str:
    names = {host.get("id"): host.get("name") or host.get("id") for host in script.get("hosts") or []}
    parts: list[str] = []
    title = script.get("title")
    if title:
        parts.append(str(title))
    for line in script.get("lines") or []:
        host = names.get(line.get("host"), line.get("host") or "")
        text = (line.get("text") or "").strip()
        if text:
            parts.append(f"{host}: {text}" if host else text)
    return "\n\n".join(parts)


def synthesize_script(
    script: dict[str, Any],
    *,
    runner: TtsRunner | None = None,
    backend: str | None = None,
) -> bytes | None:
    """Return audio bytes, or None if no backend is configured."""
    resolved = backend if backend is not None else detect_tts_backend()
    if runner is None and resolved is None:
        return None
    text = script_to_speech_text(script)
    if not text.strip():
        raise TtsError("audio script is empty")
    with tempfile.TemporaryDirectory(prefix="studio-tts-") as tmp:
        output = Path(tmp) / "overview.wav"
        if runner is not None:
            runner(text, output)
        elif resolved == "say":
            _run_say(text, output)
        elif resolved == "command":
            _run_command(text, output)
        else:
            return None
        if not output.is_file():
            # Some `say` versions write .aiff when the name is .wav
            alts = list(Path(tmp).glob("overview.*"))
            if not alts:
                raise TtsError("TTS produced no file")
            output = alts[0]
        return output.read_bytes()
