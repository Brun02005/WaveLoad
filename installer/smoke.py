"""Prueba local del ejecutable sobre audio y biblioteca descartables."""
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import uuid


def check(exe: Path, data: Path):
    os.environ["WAVELOAD_DATA_DIR"] = str(data)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from domain.track import AssetType, Track, TrackAsset
    from storage.sqlite_track_repository import SqliteTrackRepository

    bundle = exe.parent / "_internal"
    env = dict(os.environ, PATH=os.path.join(os.environ["SystemRoot"], "System32"),
               QT_QPA_PLATFORM="offscreen")
    audio = data / "señal de prueba.m4a"
    for name in ["node", "ffprobe"]:
        subprocess.run([bundle / (name + ".exe"), "-v" if name == "node" else "-version"],
                       env=env, check=True, stdout=subprocess.DEVNULL)
    subprocess.run([bundle / "ffmpeg.exe", "-v", "error", "-f", "lavfi", "-i",
                    "sine=frequency=1000:duration=125", audio], env=env, check=True)
    track = Track(uuid.uuid4(), "Prueba", duration=125)
    track.add_asset(TrackAsset(uuid.uuid4(), track.id, AssetType.AUDIO_M4A, audio))
    SqliteTrackRepository().save(track)
    proc = subprocess.Popen([exe], env=env, cwd=data)
    log = data / "waveload_error.log"
    try:
        with closing(sqlite3.connect(data / "waveload_library.db")) as db:
            for _ in range(120):
                time.sleep(1)
                if proc.poll() is not None:
                    break
                row = db.execute("SELECT spectral_cutoff_hz FROM track_analysis").fetchone()
                if row and row[0] and "WaveLoad started successfully" in log.read_text(encoding="utf-8"):
                    print(f"Inicio y análisis correctos. Corte a {row[0]} Hz.")
                    return
        raise RuntimeError(log.read_text(encoding="utf-8")[-3000:] if log.exists() else "Sin log")
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=15)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        check(Path(sys.argv[1]).resolve(), Path(folder))
