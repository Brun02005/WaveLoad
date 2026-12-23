import os
import sys
from pathlib import Path

from PySide6.QtWidgets import QApplication, QMainWindow, QMessageBox, QFileDialog
from PySide6.QtGui import QDragEnterEvent, QDropEvent

from core.config import APP_NAME
from core.download_manager import DownloadManager

from ui.background_validator import BackgroundValidator
from ui.settings_page import SettingsPage

from ui.shell.app_shell import AppShell
from ui.workspaces.downloads_workspace import DownloadsWorkspace
from ui.workspaces.library_workspace import LibraryWorkspace
from ui.workspaces.settings_workspace import SettingsWorkspace
from ui.workspaces.graph_workspace import GraphWorkspace
from ui.workspaces.collections_workspace import CollectionsWorkspace

from ui.theme.spacing import MIN_WINDOW_WIDTH, MIN_WINDOW_HEIGHT

from storage.sqlite_track_repository import SqliteTrackRepository
from services.library_service import LibraryService
from ui.mappers.track_mapper import TrackPresentationMapper
from ui.signals.library_signals import library_signals
from PySide6.QtCore import Qt, QTimer, Signal


class MainWindow(QMainWindow):
    # Puente hacia el hilo de la UI: el event bus es síncrono y
    # TrackCreatedEvent se emite desde los hilos del pool de descarga.
    _track_created = Signal(object)

    def __init__(self):
        super().__init__()
        from ui.theme.assets import apply_theme  # noqa: PLC0415
        apply_theme(QApplication.instance())
        self.setWindowTitle(APP_NAME)
        self.resize(MIN_WINDOW_WIDTH, MIN_WINDOW_HEIGHT)
        self.setMinimumSize(MIN_WINDOW_WIDTH, MIN_WINDOW_HEIGHT)

        # A nivel aplicación: lo heredan la ventana y todos los diálogos.
        from ui.theme.brand import app_icon  # noqa: PLC0415
        QApplication.instance().setWindowIcon(app_icon())

        # Habilitar Drag and Drop global
        self.setAcceptDrops(True)

        # 1. Initialize core services
        from application.bootstrap import app_container
        self.settings_service = app_container.settings_service
        self.controller = DownloadManager()
        self.settings_page = SettingsPage(settings_service=self.settings_service)
        self.validator = BackgroundValidator(use_browser_auth=self.settings_service.get_use_cookies())

        self.track_repository = app_container.track_repository
        self.library_service = app_container.library_service
        self.track_service = app_container.track_service
        self.import_use_case = app_container.import_use_case
        self.analysis_coordinator = app_container.analysis_coordinator
        self.audio_player_service = app_container.audio_player_service
        self.collection_service = app_container.collection_service
        self.tagging_service = app_container.tagging_service
        # Cada lista de pistas que se dibuja trae sus tags (género, mood…).
        TrackPresentationMapper.set_tag_provider(self.tagging_service.manual_tags)

        # Bridge Domain Events to UI Signals
        from core.event_bus import event_bus, TrackCreatedEvent
        self._track_created.connect(self._on_domain_track_created)
        event_bus.subscribe(TrackCreatedEvent, self._track_created.emit)

        # Analysis results flow back to the library UI as full-row updates.
        self.analysis_coordinator.analysis_ready.connect(self._on_track_analyzed)
        self.analysis_coordinator.quality_ready.connect(self._on_track_relocated)
        self.analysis_coordinator.engine_unavailable.connect(self._on_analysis_unavailable)
        self.analysis_coordinator.batch_finished.connect(self._on_analysis_batch_finished)
        from services.energy_calibration_service import EnergyCalibrator  # noqa: PLC0415
        self.analysis_coordinator.energy_calibrator = EnergyCalibrator(
            self.track_repository.db, self.tagging_service,
        )
        self.analysis_coordinator.energy_recalibrated.connect(
            lambda ids: [self._on_track_relocated(i) for i in ids]
        )
        self._analysis_warning_shown = False

        # 2. Build the App Shell
        self.shell = AppShell()
        self.setCentralWidget(self.shell)
        self.shell.context_panel.set_audio_player(self.audio_player_service)
        self.shell.set_player(self.audio_player_service)
        # Espacio: play/pausa desde cualquier pantalla. Un campo de texto con
        # foco se queda con la tecla (Qt le da prioridad al escribir), así que
        # no se pierde al tipear.
        from PySide6.QtGui import QKeySequence, QShortcut  # noqa: PLC0415
        self._play_shortcut = QShortcut(QKeySequence(Qt.Key_Space), self)
        self._play_shortcut.activated.connect(self._on_space)

        # 3. Instantiate Workspaces
        self.downloads_ws = DownloadsWorkspace(
            controller=self.controller,
            validator=self.validator,
            settings_service=self.settings_service,
            audio_player_service=self.audio_player_service
        )
        self.library_ws = LibraryWorkspace()
        self.settings_ws = SettingsWorkspace(self.settings_page)
        from storage.cue_repository import SqliteCueRepository  # noqa: PLC0415
        self.cue_repository = SqliteCueRepository()
        self.graph_ws = GraphWorkspace(library_service=self.library_service,
                                       cue_repository=self.cue_repository)
        self.collections_ws = CollectionsWorkspace(service=self.collection_service)
        from services.recommendation_service import RecommendationService  # noqa: PLC0415
        from ui.workspaces.discover_workspace import DiscoverWorkspace  # noqa: PLC0415
        self.discover_ws = DiscoverWorkspace(
            RecommendationService(), self.library_ws.get_all_track_dicts,
            self.audio_player_service,
        )
        from ui.workspaces.tracklist_workspace import TracklistWorkspace  # noqa: PLC0415
        self.tracklist_ws = TracklistWorkspace(
            self.library_ws.get_all_track_dicts, self.audio_player_service,
        )
        from infrastructure.audio_output import AudioOutput  # noqa: PLC0415
        from services.mix_engine import MixEngine  # noqa: PLC0415
        from ui.workspaces.console_workspace import ConsoleWorkspace  # noqa: PLC0415
        self.mix_engine = MixEngine()
        self.console_ws = ConsoleWorkspace(
            self.library_ws.get_all_track_dicts, self.mix_engine,
            AudioOutput(self.mix_engine, parent=self),
            cue_repository=self.cue_repository, collection_service=self.collection_service,
        )

        # 4. Register Workspaces with the Shell
        self.shell.register_workspace("downloads", self.downloads_ws)
        self.shell.register_workspace("discover", self.discover_ws)
        self.shell.register_workspace("tracklist", self.tracklist_ws)
        self.shell.register_workspace("library", self.library_ws)
        self.shell.register_workspace("graph", self.graph_ws)
        self.shell.register_workspace("console", self.console_ws)
        self.shell.register_workspace("collections", self.collections_ws)
        self.shell.register_workspace("settings", self.settings_ws)

        # 5. Connect Shell routing
        self.shell.sidebar.navigation_requested.connect(self._on_navigation_requested)

        # Connect Context Panel routing
        self.downloads_ws.context_changed.connect(self._on_context_changed)
        self.library_ws.track_selected.connect(self._on_library_track_selected)

        # Connect Context Panel toggle logic
        self.library_ws.toggle_panel_requested.connect(self._on_toggle_context_panel)

        # Library musical analysis (BPM / key / energy)
        self.library_ws.analyze_requested.connect(self._on_analyze_library)
        self.analysis_coordinator.progress.connect(self.library_ws.set_analysis_progress)

        # Knowledge graph: node selection reuses the library detail + compatibles.
        self.graph_ws.track_selected.connect(self._on_library_track_selected)
        self.graph_ws.toggle_panel_requested.connect(self.shell.set_context_panel_visible)

        # Connect Settings signals to sidebar folder box update
        self.settings_service.setting_changed.connect(self._on_setting_changed)
        self.shell.sidebar.open_folder_btn.clicked.connect(self._open_output_folder)
        self.shell.sidebar.change_folder_btn.clicked.connect(self._change_output_folder)

        # Connect Toolbar and Library Empty State Import
        self.shell.toolbar.import_btn.clicked.connect(self._on_import_music)
        self.library_ws.import_requested.connect(self._on_import_music)
        self.shell.toolbar.search_input.textChanged.connect(self._on_global_search)

        # 6. Initial State
        self._update_sidebar_folder()
        self._on_navigation_requested("downloads")

        # Restore context panel state
        from PySide6.QtCore import QSettings
        settings = QSettings("WaveLoad", "WaveLoad5")
        val = settings.value("context_panel_visible", False)
        # Handle string "true"/"false" vs boolean True/False across platforms
        panel_visible = str(val).lower() == "true" if isinstance(val, str) else bool(val)
        self.library_ws.btn_toggle_panel.setChecked(panel_visible)
        self.shell.set_context_panel_visible(panel_visible)

        # Connect library signals for incremental updates
        library_signals.track_added.connect(self.library_ws.add_track)
        library_signals.track_updated.connect(self.library_ws.update_track)
        library_signals.track_removed.connect(self.library_ws.remove_track)

        # Clic derecho y Supr sobre pistas, en la Librería y en Colecciones.
        from ui.controllers.track_actions import TrackActions  # noqa: PLC0415
        self.track_actions = TrackActions(
            self.library_service, self.track_repository, self.analysis_coordinator,
            self.audio_player_service, parent=self,
            tagging_service=self.tagging_service,
            collection_service=self.collection_service,
            settings_service=self.settings_service,
        )
        self.track_actions.attach(self.library_ws.table)
        self.track_actions.attach(
            self.collections_ws.table,
            extra_actions=self.collections_ws.table_extra_actions,
            on_delete=self.collections_ws.table_delete,
        )
        self.track_actions.tracks_removed.connect(self._on_tracks_removed)
        self.track_actions.track_relocated.connect(self._on_track_relocated)
        self.track_actions.tags_changed.connect(self._on_tags_changed)
        self.track_actions.redownload_progress.connect(self.library_ws.set_improve_progress)
        self.track_actions.redownload_waiting.connect(self.library_ws.set_improve_waiting)
        from services.track_prep_service import TrackPrepService  # noqa: PLC0415
        self.track_actions.prep_service = TrackPrepService(
            self.track_repository, self.cue_repository, self.tagging_service,
        )
        self.track_actions.prep_progress.connect(self.library_ws.set_prep_progress)
        self.track_actions.prep_progress.connect(self.console_ws.browser.show_prep_progress)
        self.track_actions.track_prepared.connect(self._on_track_relocated)
        self.track_actions.track_prepared.connect(self.console_ws.reload_cues)
        self.library_ws.prep_cancelled.connect(self.track_actions.cancel_prepare)
        self.library_ws.cleanup_requested.connect(self._on_cleanup_names)
        from infrastructure.recycle_bin import send_to_recycle_bin  # noqa: PLC0415
        from services.conversion_service import ConversionService  # noqa: PLC0415
        self.track_actions.conversion_service = ConversionService(self.track_repository, send_to_recycle_bin)
        self.track_actions.convert_progress.connect(self.library_ws.set_convert_progress)
        self.library_ws.convert_cancelled.connect(self.track_actions.cancel_convert)
        self.console_ws.browser.prepare_requested.connect(self.track_actions.prepare)
        # La opción de marcar cues al cargar se recuerda entre sesiones.
        self.console_ws.browser.auto_cues.setChecked(self.settings_service.get_auto_cues_on_load())
        self.console_ws.browser.auto_cues.toggled.connect(self.settings_service.set_auto_cues_on_load)
        self.track_actions.track_redownloaded.connect(self._on_track_redownloaded)
        self.library_ws.improve_requested.connect(self.track_actions.redownload)
        self.library_ws.improve_cancelled.connect(self.track_actions.cancel_redownload)
        # Al cerrar no se empiezan más: la app no se queda bajando sin ventana.
        QApplication.instance().aboutToQuit.connect(self.track_actions.cancel_redownload)
        self.track_actions.crates_changed.connect(self.collections_ws.on_crate_changed)
        self.track_actions.find_similar_requested.connect(self._on_find_similar)
        # El doble clic de esta lista carga en un deck: no debe además escucharse abajo.
        self.track_actions.attach(self.console_ws.browser.table, double_click_plays=False)
        self.graph_ws.console_requested.connect(self._on_set_to_console)
        self.track_actions.load_on_deck_requested.connect(self._on_load_on_deck)
        self.track_actions.try_transition_requested.connect(self._on_try_transition)
        self.discover_ws.mix_requested.connect(self._on_try_transition)
        # Los dos no pueden sonar a la vez: cada uno calla al otro.
        self.console_ws.playback_started.connect(self.audio_player_service.pause)
        self.audio_player_service.playback_started.connect(lambda *_: self.console_ws.pause_all())
        QApplication.instance().aboutToQuit.connect(self.console_ws.shutdown)
        self.discover_ws.download_requested.connect(self.downloads_ws.enqueue)
        self.downloads_ws.batch_settled.connect(self.discover_ws.on_downloads_settled)
        library_signals.track_added.connect(self.discover_ws.on_track_added)
        self.tracklist_ws.download_requested.connect(self.downloads_ws.enqueue)
        self.downloads_ws.batch_settled.connect(self.tracklist_ws.on_downloads_settled)
        library_signals.track_added.connect(self.tracklist_ws.on_track_added)

        # La hoja de estilos ya se aplicó a nivel aplicación en apply_theme(),
        # antes de crear los widgets. Aplicarla acá, con el árbol entero ya
        # armado, lo re-estilaba todo de golpe: es donde la app crasheaba con
        # el estilo nativo de Windows 11.

        # Defer library loading slightly to allow UI to render the loading state
        QTimer.singleShot(100, self._load_initial_library_data)

    def _load_initial_library_data(self):
        """Fetches tracks from the backend and maps them for presentation."""
        # 1. Ask Application Service for Domain Objects
        domain_tracks = self.library_service.get_all_tracks()

        # 2. Map Domain Objects to Presentation Models (Dicts/ViewModels)
        presentation_tracks = TrackPresentationMapper.to_presentation_list(domain_tracks)

        # 3. Hand to the UI layer
        self.library_ws.set_tracks(presentation_tracks)

        # 4. Lo que todavía no tiene su calidad medida se mide en segundo plano.
        self.analysis_coordinator.measure_missing_quality(domain_tracks)
        # La escala de energía depende de toda la librería: se pone al día al abrir.
        self.analysis_coordinator.recalibrate_energy()

    def _on_domain_track_created(self, event):
        """Bridge between Domain background events and the UI thread."""
        # event.track is a domain.track.Track
        presentation_track = TrackPresentationMapper.to_presentation(event.track)
        # Emitting a Qt signal is thread-safe; it will cross the thread boundary safely
        library_signals.track_added.emit(presentation_track)

        # Kick off musical analysis (BPM / key / energy) for the new track.
        path = self.analysis_coordinator._primary_audio_path(event.track)
        if path:
            self.analysis_coordinator.analyze_track(str(event.track.id), path)

    def _on_track_analyzed(self, track_id: str, result):
        """Analysis finished: re-map the track and push a full-row update."""
        import uuid  # noqa: PLC0415
        track = self.track_repository.get_by_id(uuid.UUID(track_id))
        if track:
            library_signals.track_updated.emit(TrackPresentationMapper.to_presentation(track))

    def _on_tracks_removed(self, track_ids: list):
        """Pistas quitadas de la librería: cada pantalla que las muestra se
        entera, y el panel de detalles deja de mostrar algo que ya no existe."""
        self.library_ws.remove_tracks(track_ids)
        self.collections_ws.reload()
        self.graph_ws.forget_tracks(track_ids)
        self.shell.context_panel.show_empty_state()

    def _on_tags_changed(self, track_ids: list):
        """Cambiaron etiquetas: se redibujan esas filas, las colecciones (una
        capa puede filtrar por esas etiquetas) y el panel si muestra una."""
        tracks = TrackPresentationMapper.to_presentation_list(
            self.track_repository.get_by_ids(track_ids)
        )
        for track in tracks:
            library_signals.track_updated.emit(track)
        self.collections_ws.reload()
        panel = self.shell.context_panel
        actual = next((t for t in tracks if t["id"] == panel.current_track_id), None)
        if actual is not None:
            self._on_library_track_selected(actual)

    def _on_track_redownloaded(self, track_id: str, new_path: str):
        """Archivo nuevo: se redibuja la fila y se vuelve a analizar, porque el BPM
        y el tono se calcularon sobre el audio viejo."""
        self._on_track_relocated(track_id)
        self.analysis_coordinator.analyze_track(track_id, new_path)

    def _on_cleanup_names(self, fixes: list):
        """Muestra los cambios propuestos y aplica los que el usuario dejó tildados."""
        from services.library_service import audio_path  # noqa: PLC0415
        from services.metadata_cleanup_service import write_file_tags  # noqa: PLC0415
        from ui.dialogs.metadata_cleanup_dialog import MetadataCleanupDialog  # noqa: PLC0415
        if not fixes:
            return
        dialog = MetadataCleanupDialog(fixes, self)
        if dialog.exec() != MetadataCleanupDialog.DialogCode.Accepted:
            return
        import uuid  # noqa: PLC0415
        for fix in dialog.selected():
            self.track_repository.update_names(fix.track_id, fix.new_title, fix.new_artist)
            track = self.track_repository.get_by_id(uuid.UUID(fix.track_id))
            path = audio_path(track) if track else None
            if path is not None:
                write_file_tags(path, fix.new_title, fix.new_artist)
            self._on_track_relocated(fix.track_id)

    def _on_track_relocated(self, track_id: str):
        """Redibuja la fila de una pista que cambió (archivo o calidad medida)."""
        import uuid  # noqa: PLC0415
        track = self.track_repository.get_by_id(uuid.UUID(track_id))
        if track:
            library_signals.track_updated.emit(TrackPresentationMapper.to_presentation(track))

    def _on_analysis_unavailable(self, reason: str):
        """El motor de análisis no carga: se avisa una vez por sesión, no una
        por cada track descargado."""
        if self._analysis_warning_shown:
            return
        self._analysis_warning_shown = True
        msg = QMessageBox(self)
        msg.setWindowTitle("Análisis no disponible")
        msg.setIcon(QMessageBox.Warning)
        msg.setText(
            "No se pudo cargar el motor de análisis musical, así que los tracks "
            "no van a tener BPM, tonalidad ni energía.\n\n"
            "Las descargas y la librería siguen funcionando con normalidad."
        )
        msg.setDetailedText(reason)
        msg.exec()

    def _on_analysis_batch_finished(self, ok: int, failed: int):
        QMessageBox.information(
            self, "Análisis terminado",
            f"Se analizaron {ok} pistas. {failed} no se pudieron analizar "
            "(archivo dañado, formato no soportado o inaccesible).",
        )

    def _on_analyze_library(self):
        """User asked to (re)analyse the whole library.

        Forces a full re-analysis so any tracks measured with an older, less
        accurate algorithm get corrected BPM/key values.
        """
        tracks = self.library_service.get_all_tracks()
        queued = self.analysis_coordinator.analyze_library(tracks, force=True)
        if queued == 0 and not self.analysis_coordinator.engine_error():
            QMessageBox.information(self, "WaveLoad", "No hay pistas para analizar.")

    def _on_space(self):
        """En la Consola, la barra toca los dos decks; en el resto, el reproductor."""
        if self.shell.workspace_stack.currentWidget() is self.console_ws:
            self.console_ws.toggle_both()
        else:
            self.audio_player_service.toggle_current()

    def _on_set_to_console(self, track_ids: list):
        self._on_navigation_requested("console")
        self.console_ws.load_set(track_ids)

    def _on_load_on_deck(self, deck: int, track: dict):
        self._on_navigation_requested("console")
        self.console_ws.load_track(deck, track)

    def _on_try_transition(self, first: dict, second: dict):
        self._on_navigation_requested("console")
        self.console_ws.load_track(0, first)
        self.console_ws.load_track(1, second)

    def _on_find_similar(self, track: dict):
        self._on_navigation_requested("discover")
        self.discover_ws.set_seed(track)

    def _on_navigation_requested(self, key: str):
        from ui.shell.sidebar import NAV_TITLES  # noqa: PLC0415
        if key != "discover":
            self.discover_ws.deactivate()
        if key != "console":
            self.console_ws.deactivate()
        self.shell.sidebar.set_active(key)
        self.shell.toolbar.set_title(NAV_TITLES.get(key, ""))
        if key == "downloads":
            self.shell.switch_workspace(self.downloads_ws)
            # Downloads might have its own panel logic later, for now hide it
            self.shell.set_context_panel_visible(False)
        elif key == "console":
            self.shell.switch_workspace(self.console_ws)
            self.shell.set_context_panel_visible(False)
            self.console_ws.activate()
        elif key == "discover":
            self.shell.switch_workspace(self.discover_ws)
            self.shell.set_context_panel_visible(False)
            self.discover_ws.activate()
        elif key == "tracklist":
            self.shell.switch_workspace(self.tracklist_ws)
            self.shell.set_context_panel_visible(False)
            self.tracklist_ws.activate()
        elif key == "library":
            self.shell.switch_workspace(self.library_ws)
            # Restore to user's preference
            self.shell.set_context_panel_visible(self.library_ws.btn_toggle_panel.isChecked())
        elif key == "graph":
            self.shell.switch_workspace(self.graph_ws)
            self.shell.set_context_panel_visible(self.graph_ws.btn_info.isChecked())
            self.graph_ws.ensure_built()
        elif key == "collections":
            self.shell.switch_workspace(self.collections_ws)
            self.shell.set_context_panel_visible(False)
            self.collections_ws.activate()
        elif key == "settings":
            self.shell.switch_workspace(self.settings_ws)
            self.shell.set_context_panel_visible(False)

    def _on_context_changed(self, metadata: dict):
        if not metadata:
            self.shell.context_panel.show_empty_state()
            return

        # Only populate context panel if it's visible, though we could populate it invisibly.
        # Actually, it's better to populate it so if user opens it, data is there.
        self.shell.context_panel.show_track_details(metadata)

    def _on_library_track_selected(self, metadata: dict):
        """Library selection: show details plus harmonically compatible tracks."""
        self._on_context_changed(metadata)
        if not metadata or metadata.get("is_multi"):
            return
        if metadata.get("key") in (None, "—"):
            return  # not analysed yet — nothing to match against
        from services.compatibility_service import CompatibilityService  # noqa: PLC0415
        pool = self.library_ws.get_all_track_dicts()
        compatibles = CompatibilityService.find_compatible(metadata, pool)
        self.shell.context_panel.set_compatibles(compatibles)

    def _on_toggle_context_panel(self, visible: bool):
        self.shell.set_context_panel_visible(visible)
        from PySide6.QtCore import QSettings
        settings = QSettings("WaveLoad", "WaveLoad5")
        settings.setValue("context_panel_visible", visible)

    def _on_global_search(self, query: str):
        # Only route search to the library workspace for now
        # Auto-switch to library if not there? The philosophy is that search is global.
        # For Sprint 2, just pass it to library workspace.
        self.library_ws.apply_search(query)
        if self.shell.workspace_stack.currentWidget() != self.library_ws:
            self._on_navigation_requested("library")

    def _on_import_music(self):
        """Handles the import workflow, triggered from Toolbar or Empty State."""
        from ui.dialogs.import_selection_dialog import WLImportSelectionDialog

        dialog = WLImportSelectionDialog(self)
        result = dialog.exec()

        if result == 0:
            return  # Cancelled

        paths = []
        if result == 1:
            files, _ = QFileDialog.getOpenFileNames(
                self, "Importar Archivos", str(self.settings_service.get_output_dir()),
                "Archivos de Audio (*.mp3 *.wav *.flac *.m4a *.aiff);;Todos los archivos (*.*)"
            )
            paths = files
        elif result == 2:
            folder = QFileDialog.getExistingDirectory(self, "Importar Carpeta", str(self.settings_service.get_output_dir()))
            if folder:
                paths = [folder]

        if not paths:
            return

        # Start Use Case
        from ui.dialogs.import_progress_dialog import ImportProgressDialog, ImportSummaryDialog

        signals = self.import_use_case.execute(paths)
        if not signals:
            QMessageBox.information(self, "Importación", "No se encontraron archivos de audio soportados.")
            return

        # Show non-blocking progress dialog
        self.progress_dialog = ImportProgressDialog(self)

        def on_progress(current, total, text):
            self.progress_dialog.update_progress(current, total, text)

        def on_finished(stats):
            self.progress_dialog.accept() # Close progress dialog
            # Show summary
            summary = ImportSummaryDialog(stats, self)
            summary.exec()

        signals.progress.connect(on_progress)
        signals.finished.connect(on_finished)

        self.progress_dialog.show()

    def _on_setting_changed(self, key: str, value: any):
        if key == "output_dir":
            self._update_sidebar_folder()

    def _update_sidebar_folder(self):
        out_dir = self.settings_service.get_output_dir()
        self.shell.sidebar.set_output_path(str(out_dir))

    def _open_output_folder(self):
        out_dir = self.settings_service.get_output_dir()
        try:
            os.startfile(out_dir)
        except Exception as e:
            QMessageBox.critical(self, "WaveLoad", f"No se pudo abrir la carpeta:\n{e}")

    def _change_output_folder(self):
        out_dir = self.settings_service.get_output_dir()
        new_dir = QFileDialog.getExistingDirectory(self, "Seleccionar Carpeta de Descargas", str(out_dir))
        if new_dir:
            success = self.settings_service.set_output_dir(new_dir)
            if not success:
                from ui.components.dialogs import show_error_dialog
                show_error_dialog(self, "Error de Configuración", "No se pudo configurar la carpeta de salida.\nVerifica que tengas permisos de escritura.")

    def dragEnterEvent(self, event: QDragEnterEvent):
        if event.mimeData().hasUrls() or event.mimeData().hasText():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent):
        mime = event.mimeData()
        urls_to_add = []
        if mime.hasUrls():
            urls_to_add = [u.toString() for u in mime.urls()]
        elif mime.hasText():
            urls_to_add = mime.text().splitlines()

        if urls_to_add:
            if self.shell.workspace_stack.currentWidget() == self.downloads_ws:
                self.downloads_ws.append_urls_from_drop(urls_to_add)
                event.acceptProposedAction()
            else:
                self._on_navigation_requested("downloads")
                self.downloads_ws.append_urls_from_drop(urls_to_add)
                event.acceptProposedAction()