"""Run one interruptible synthesis process, releasing all its model memory on exit."""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from . import audio


def interpreter():
    root = Path(sys.prefix) / "studio-speech"
    return root / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def _run(command, work, check_interrupt):
    env = {**os.environ, "HF_HUB_OFFLINE": "1", "PYTHONUTF8": "1"}
    with subprocess.Popen(
        command, cwd=work, env=env, stdin=subprocess.DEVNULL
    ) as process:
        try:
            while True:
                check_interrupt()
                try:
                    status = process.wait(timeout=0.25)
                    break
                except subprocess.TimeoutExpired:
                    continue
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
    if status or not (work / "speech.wav").is_file():
        reason = work / "error.txt"
        if reason.is_file():
            raise RuntimeError(reason.read_text(encoding="utf-8"))
        raise RuntimeError(
            "Speech generation failed. Check the model files and the instance log."
        )


def synthesize(engine, operation, directory, *, reference_audio, **options):
    from comfy import model_management

    device = model_management.get_torch_device()
    request = dict(
        engine=engine,
        operation=operation,
        device=str(device),
        directory=str(directory.absolute()),
        **options,
    )
    with tempfile.TemporaryDirectory(prefix="studio-speech-") as tmp:
        work = Path(tmp)
        if reference_audio is not None:
            audio.write_reference(work / "reference.wav", reference_audio, engine)
        python = interpreter()
        if not python.is_file():
            raise RuntimeError("Reinstall Studio Manager to restore speech support.")
        command = [str(python), str(Path(__file__).with_name("worker.py").absolute())]
        (work / "request.json").write_text(json.dumps(request), encoding="utf-8")
        model_management.throw_exception_if_processing_interrupted()
        if device.type != "cpu":
            model_management.unload_all_models()
        _run(command, work, model_management.throw_exception_if_processing_interrupted)
        return audio.read_output(work / "speech.wav")
