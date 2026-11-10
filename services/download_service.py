import logging
import yt_dlp
from core.ytdlp_runtime import ytdlp_options
from typing import Callable, Optional

from core.audio_formats import YTDLP_AUDIO_FORMAT, YTDLP_FALLBACK_ARGS
from services.cookie_service import cookie_service

logger = logging.getLogger(__name__)

class DownloadService:
    """
    Handles the execution of yt-dlp for downloading media.
    Separates the yt-dlp specific options from the worker thread.
    """

    @classmethod
    def download(
        cls,
        url: str,
        output_template: str,
        audio_quality: str,
        progress_hook: Callable[[dict], None],
        use_cookies: bool = True,
    ):
        """
        Executes the yt-dlp download process.
        """
        # Con las cookies apagadas en Ajustes no se toca ningún navegador.
        cookie_file = cookie_service.get_cookie_file() if use_cookies else None

        opts = ytdlp_options(**{
            "format": YTDLP_AUDIO_FORMAT,
            "outtmpl": output_template,
            "windowsfilenames": True,
            "noplaylist": True,
            "progress_hooks": [progress_hook],
            # Un respiro entre los pedidos de cada tema: sin esto, una playlist larga se
            # parece a un robot y YouTube la corta.
            "sleep_interval_requests": 0.75,
            # Note: We do post-processing separately now, so NO ffmpeg here in yt-dlp
            # We just download the best audio format.
        })
        if cookie_file:
            opts["cookiefile"] = cookie_file

        try:
            logger.debug(f"Starting download for {url}")
            with yt_dlp.YoutubeDL(opts) as ydl:
                ydl.download([url])
        except Exception as e:
            err_text = str(e).lower()
            is_auth_error = any(p in err_text for p in (
                "sign in", "login required", "http error 403",
                "this video is only available",
            ))
            if cookie_file and is_auth_error:
                logger.warning(f"Auth error with cookies for {url}. Retrying without cookies...")
                opts["cookiefile"] = None
                with yt_dlp.YoutubeDL(opts) as ydl:
                    ydl.download([url])
            elif "requested format is not available" in err_text or "http error 403" in err_text:
                # Último recurso: da el audio de un video de 360p, pero es mejor
                # que no bajar nada, y el detector de calidad lo va a marcar.
                logger.warning(f"Formato por defecto no disponible para {url}; se usan clientes alternativos.")
                opts["extractor_args"] = YTDLP_FALLBACK_ARGS
                with yt_dlp.YoutubeDL(opts) as ydl:
                    ydl.download([url])
            else:
                raise e
