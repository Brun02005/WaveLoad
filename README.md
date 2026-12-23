# WaveLoad v3

WaveLoad te ayuda a preparar sets de DJ. Podés organizar tu música, analizar BPM, tono y energía, identificar temas de un set y ensayar transiciones en dos decks.

**[Descargar WaveLoad para Windows 10 y 11 de 64 bits](https://github.com/Brun02005/WaveLoad/releases/latest/download/WaveLoad-Setup-x64.msi)** · [Ver capturas](https://brun02005.github.io/WaveLoad/) · [Versiones y SHA-256](https://github.com/Brun02005/WaveLoad/releases/latest)

1. Abrí `WaveLoad-Setup-x64.msi` y seguí el asistente en español. Incluye Python, FFmpeg y Node.js.
2. Iniciá WaveLoad desde el escritorio o el menú Inicio. Podés importar música local sin conexión.
3. Para actualizar, cerrá WaveLoad y ejecutá el nuevo MSI. Para desinstalarlo, usá Aplicaciones en la configuración de Windows.

Windows puede mostrar un aviso de editor desconocido porque el MSI no tiene firma digital. Descargalo desde este repositorio. Podés comparar el resultado de `Get-FileHash .\WaveLoad-Setup-x64.msi` en PowerShell con el SHA-256 publicado en la misma versión.

La instalación guarda la biblioteca en `%LOCALAPPDATA%\WaveLoad`. Desinstalar conserva la biblioteca y tu música. Los archivos descargados van por defecto a la carpeta WaveLoad del escritorio. Podés elegir otra carpeta en la app.

El análisis de BPM, tono y energía es local. Las búsquedas y descargas usan servicios externos y pueden usar cookies del navegador para el sitio solicitado. “Identificar escuchando” consulta a Shazam mediante una integración no oficial. Usá contenido que tengas derecho a descargar.

## Stack

- **Lenguaje:** Python 3
- **UI:** capa `ui/` (aplicación de escritorio)
- **Persistencia:** SQLite (librería local del usuario)
- **Testing:** pytest (unit + e2e)
- **Empaquetado:** PyInstaller (`WaveLoad.spec`)

## Arquitectura

Separación por capas para mantener el dominio independiente de la infraestructura:

```
domain/          Entidades y reglas de negocio
application/     Casos de uso
services/        Servicios de aplicación
infrastructure/  Adaptadores (DB, APIs externas, filesystem)
core/            Utilidades transversales
workers/         Tareas en segundo plano
ui/              Interfaz de escritorio
storage/         Acceso a almacenamiento
tools/           Scripts auxiliares
tests/           Suite de pruebas
```

Documentación de diseño: ver `ARQUITECTURA.md` y `ESTADO.md`.

## Desarrollo

```bash
python -m venv .venv
# Windows
.venv\Scripts\activate
# Linux/Mac
source .venv/bin/activate

pip install -r requirements.lock       # versiones exactas con las que pasa la suite
pip install pytest                     # sólo para correr los tests

python main.py
```

### Generar el instalador

Usá Python 3.13 x64 con el entorno anterior, FFmpeg y FFprobe de la distribución de Gyan (con `LICENSE` y `README.txt` junto a `bin`) y Node.js en PATH. Extraé [WiX 3.14.1, wix314-binaries.zip](https://github.com/wixtoolset/wix3/releases/tag/wix3141rtm) en `build\wix`. Desde PowerShell en la raíz del proyecto, ejecutá

```powershell
.venv\Scripts\python.exe -m pip install pyinstaller==6.22.3
.\installer\build.ps1 -Version 3.0.0
```

El proceso descarga avisos de licencia y genera el MSI y su archivo SHA-256 en `dist\`. Para publicar una actualización, aumentá la versión y mantené el nombre del archivo para conservar los enlaces de descarga.

Para probar el inicio y la medición de calidad con audio sintético y una base temporal, ejecutá lo siguiente después de instalar el MSI.

```powershell
.venv\Scripts\python.exe installer\smoke.py "$env:LOCALAPPDATA\Programs\WaveLoad\WaveLoad.exe"
```

`requirements.txt` declara las dependencias directas con su versión mínima;
`requirements.lock` fija el entorno completo. Usá el lock para desarrollar y
para empaquetar: un `pip install` sin versiones fijas trajo en el pasado un
Python sin `librosa` y el análisis falló en silencio.

### Verificación

```bash
python -m pytest -q                          # suite headless (servicios, sin Qt)
python tools/smoke_collections_ui.py         # UI de Colecciones sobre una librería sintética
python tools/visual_check.py                 # capturas contra tests/visual_baseline (--update para aceptar)
```

`WAVELOAD_DATA_DIR=<carpeta>` hace que la app use otra carpeta de datos (base,
log, caché): sirve para probar sobre una copia sin tocar la librería real.
`WAVELOAD_DEBUG=1` sube el log a nivel DEBUG.

## Datos del usuario

La librería musical (`*.db`), los logs, dumps y descargas (`mp3_downloads/`) **no se versionan** — son datos locales de cada usuario y están ignorados en `.gitignore`.
