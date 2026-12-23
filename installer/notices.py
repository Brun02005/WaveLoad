"""Reúne los avisos de los componentes de la distribución para Windows."""
import importlib.metadata as metadata
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.request import urlopen


def main():
    dest = Path("dist/WaveLoad/Licenses")
    dest.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(Path(sys.base_prefix) / "LICENSE.txt", dest / "Python.txt")
    ffmpeg = Path(shutil.which("ffmpeg")).resolve().parents[1]
    for name in ("LICENSE", "README.txt"):
        shutil.copyfile(ffmpeg / name, dest / ("FFmpeg-" + name))

    node = subprocess.check_output(["node", "-v"], text=True).strip()
    for name, url in {
        "Node.txt": f"https://raw.githubusercontent.com/nodejs/node/{node}/LICENSE",
        "LGPL-3.0.txt": "https://raw.githubusercontent.com/qt/qtbase/v6.12.0/LICENSES/LGPL-3.0-only.txt",
    }.items():
        with urlopen(url, timeout=45) as response:
            (dest / name).write_bytes(response.read())

    index = [
        "WaveLoad | Componentes de terceros",
        "FFmpeg y FFprobe (GPLv3) | Fuente y configuración en FFmpeg-README.txt",
        "Qt y PySide6 (LGPLv3) | https://download.qt.io/official_releases/",
        "Inter (OFL) | _internal/ui/assets/fonts/Inter-LICENSE.txt",
        f"Node.js {node} | https://github.com/nodejs/node/tree/{node}",
        "", "Entorno Python de compilación",
    ]
    for line in Path("requirements.lock").read_text(encoding="utf-8").splitlines():
        if "==" not in line or line.startswith("#"):
            continue
        name = line.split("==")[0]
        package = metadata.distribution(name)
        index.append(f"{name} {package.version} | https://pypi.org/project/{name}/{package.version}/")
        for file in package.files or []:
            if not file.parts[0].endswith(".dist-info"):
                continue
            if not file.parts[1].lower().startswith(("licen", "copying", "notice")):
                continue
            target = dest / name / Path(*file.parts[1:])
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(package.locate_file(file), target)
    (dest / "LEEME.txt").write_text("\n".join(index), encoding="utf-8")


if __name__ == "__main__":
    main()
