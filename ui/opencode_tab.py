"""OpenCode activity tab: sessions list + per-session todo breakdown (Fase 2)
plus Go subscription usage panel (Fase 2.1, R0).

Single experience centred on OpenCode: the left zone lists sessions
(hour, title, project, model, todo indicator) and the right zone shows
the internal ``todo`` breakdown of the selected session, grouped by
state. Todo contents are loaded on demand for the selected session only
through :func:`core.opencode_source.get_session_todos`, in a background
``QThread`` worker, so the interface never blocks on the (potentially
very large) local database.

The usage section at the top shows the consumption *reported by
OpenCode* (monthly / weekly / 5-hour rolling windows) through
:mod:`core.opencode_usage`, fetched off the GUI thread. Only
percentages and reset instants are ever displayed; the bearer key lives
exclusively in :mod:`core.opencode_usage` memory and is never shown.

Privacy: only ``todo`` contents/status/priority/position/dates of the
selected session plus minimal session metadata are ever displayed. No
prompts, transcripts, reasoning, tool arguments, patches, diffs, file
contents or other sessions' data are read or shown.
"""

from __future__ import annotations

import html
import logging

from datetime import datetime, timezone
from typing import Any

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.opencode_cache import OpencodeCache
from core.task_manager import parse_timestamp
from ui.tasks_components import EmptyState, UsageMeter

logger = logging.getLogger(__name__)
SESSION_HEADERS = ["Hora", "Título", "Proyecto", "Modelo", "Tareas"]
SESSION_ROW_LIMIT = 200
OPENCODE_AUTO_SYNC_SECONDS = 300
#: Throttle between automatic Go usage queries (manual refresh via the
#: button always bypasses it). Matches the Fase 2.1 reference value.
USAGE_AUTO_SYNC_SECONDS = 60
PLACEHOLDER = "—"

#: Detail groups in display order: (todo status, caption).
_DETAIL_GROUPS: tuple[tuple[str, str], ...] = (
    ("in_progress", "En curso"),
    ("pending", "Pendientes"),
    ("completed", "Completadas"),
)
_OTHER_GROUP_KEY = "other"
_OTHER_GROUP_CAPTION = "Otros estados"

#: Visual-only mapping of detail group captions to the ``group``
#: dynamic property consumed by QSS (``#todoGroup`` / ``#todoItem``).
#: Never affects grouping or classification in :func:`group_todos`.
_GROUP_STYLE_KEYS = {
    "En curso": "progress",
    "Pendientes": "pending",
    "Completadas": "done",
    _OTHER_GROUP_CAPTION: "other",
}

#: Friendly text for todo-source degradation reasons (no internals).
_TODO_REASON_TEXT = {
    "no_todo_table": "esta base de datos no incluye tabla de tareas internas.",
    "no_todo_metadata": "el formato de la tabla de tareas no es compatible.",
    "query_failed": "la lectura de tareas falló.",
}

_TODO_TRUNCATED_NOTE = (
    "Se muestran como máximo 500 tareas de la sesión."
)

#: Process-wide strong references to retired TodoWorkers. Dropping the
#: last Python reference destroys the C++ QThread immediately, even
#: mid-``run()`` — and that includes the tab's own retired list when
#: the tab itself is garbage-collected. This registry outlives any
#: single view: entries remove themselves in :meth:`TodoWorker._reap`
#: once joined, so it never grows permanently and never destroys a
#: running thread.
_LIVE_WORKERS: set[QThread] = set()  # TodoWorker + UsageWorker + SyncWorker


class TodoWorker(QThread):
    """Load one session's todos off the GUI thread.

    Emits ``succeeded(session_id, result)`` with the
    :func:`get_session_todos` payload, or ``failed(session_id, kind)``
    with ``"not_found"`` when the session/database is missing and
    ``"error"`` otherwise. Kinds carry no todo content and no internal
    error text.

    Lifetime: workers are intentionally parentless and reaped through
    :meth:`_reap` on ``finished``, so a running thread is never
    destroyed directly (not by raising a new selection, not by
    ``cleanup()`` and not by view teardown). Discarding only drops the
    tab reference — it never calls ``disconnect()`` on a possibly
    running worker, because mutating PySide signal connections from
    the GUI thread while the worker thread may be emitting aborts the
    process. Stale results stay ignored through the tab generation
    counter, and Qt auto-disconnects every slot if the view is
    destroyed first. The thread finishes quietly on its own, joins in
    :meth:`_reap`, and then frees itself.
    """

    succeeded = Signal(str, dict)
    failed = Signal(str, str)

    def __init__(self, db_path: str, session_id: str, limit: int,
                 parent: QWidget | None = None) -> None:
        # NOTE: parent is accepted for API compatibility but deliberately
        # ignored: parenting the worker to the view would let view
        # teardown destroy a running QThread. See class docstring.
        super().__init__(None)
        self._db_path = db_path
        self._session_id = session_id
        self._limit = limit
        self._gen = 0
        self.finished.connect(self._reap)

    def _reap(self) -> None:
        """Join the just-finished thread, then schedule self-deletion.

        Runs in the GUI thread (queued connection). ``finished`` is
        emitted while the OS thread is still marked running, so
        deleting here directly would still hit "Destroyed while thread
        is still running". The thread is already past ``run()``, hence
        ``wait()`` joins promptly without stalling the interface; the
        bound keeps the shutdown path safe as well. Finally the worker
        leaves the process-wide registry: from here on nothing
        references it and ``deleteLater()`` frees a fully stopped
        thread.
        """
        try:
            self.wait(10000)
        except RuntimeError:
            pass
        _LIVE_WORKERS.discard(self)
        # Un solo deleteLater: el anterior duplicado programaba dos
        # eventos DeferredDelete sin necesidad.
        try:
            self.deleteLater()
        except RuntimeError:
            pass

    def run(self) -> None:
        from core import opencode_source

        session_id = self._session_id
        try:
            result = opencode_source.get_session_todos(
                self._db_path, session_id, limit=self._limit)
        except opencode_source.OpencodeNotFound:
            self.failed.emit(session_id, "not_found")
        except Exception as exc:  # never crash the UI; content never leaves here  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/opencode_tab.py:run fallo ignorado: %r", exc)
            self.failed.emit(session_id, "error")
        else:
            if isinstance(result, dict):
                self.succeeded.emit(session_id, result)
            else:  # pragma: no cover - defensive, contract is a dict
                self.failed.emit(session_id, "error")


class UsageWorker(QThread):
    """Fetch the Go subscription usage off the GUI thread.

    Emits ``succeeded(snapshot)`` or ``failed(kind, message)``. The
    bearer key never leaves :mod:`core.opencode_usage` memory; signals
    carry only percentages, timestamps and sanitised messages (the
    ``kind`` attribute of :class:`core.opencode_usage.UsageError`).

    Lifetime mirrors :class:`TodoWorker`: parentless, process-wide
    strong reference from birth (shared ``_LIVE_WORKERS`` registry),
    reaped through :meth:`_reap` once joined. Stale results stay
    ignored through the tab usage-generation counter, and Qt
    auto-disconnects every slot if the view is destroyed first.
    """

    succeeded = Signal(dict)
    failed = Signal(str, str)

    def __init__(self, timeout: int = 15,
                 parent: QWidget | None = None) -> None:
        # NOTE: parent is accepted for API compatibility but deliberately
        # ignored: parenting the worker to the view would let view
        # teardown destroy a running QThread. See class docstring.
        super().__init__(None)
        self._timeout = timeout
        self._gen = 0
        self.finished.connect(self._reap)

    def _reap(self) -> None:
        """Join the just-finished thread, then schedule self-deletion.

        Same contract as :meth:`TodoWorker._reap`: ``finished`` is
        emitted while the OS thread is still marked running, so the
        thread is joined first (the query is bounded by the network
        timeout and never waits on the GUI thread), then the worker
        leaves the process-wide registry and frees itself.
        """
        try:
            self.wait(10000)
        except RuntimeError:
            pass
        _LIVE_WORKERS.discard(self)
        try:
            self.deleteLater()
        except RuntimeError:
            pass

    def run(self) -> None:
        try:
            from core import opencode_usage

            snapshot = opencode_usage.fetch_usage(timeout=self._timeout)
        except Exception as exc:  # never crash the thread on UI's behalf  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/opencode_tab.py:run fallo ignorado: %r", exc)
            kind = getattr(exc, "kind", "error")
            self.failed.emit(str(kind), str(exc) or "Error desconocido.")
        else:
            self.succeeded.emit(snapshot)


class SyncWorker(QThread):
    """Sync OpenCode sessions off the GUI thread (collect + cache write).

    Antes ``collect()`` — subprocess CLI de hasta 60 s, escaneo SQLite y
    reescritura de la caché con ``fsync`` — corría en ``showEvent``/
    ``_refresh_opencode`` sobre el hilo GUI y congelaba la ventana.
    Ahora corre aquí; la pestaña solo aplica el resultado ya calculado.

    Patrón de resultado por atributo (como ``MediaScanThread``): las
    señales no llevan payload, el slot lee :attr:`result`. Lifetime
    mirrors :class:`TodoWorker`: parentless, process-wide strong
    reference from birth (shared ``_LIVE_WORKERS`` registry), reaped
    through :meth:`_reap` once joined.
    """

    succeeded = Signal()
    failed = Signal()

    def __init__(self, cache: Any, parent: QWidget | None = None) -> None:
        # NOTE: parent is deliberately ignored (see TodoWorker).
        super().__init__(None)
        self._cache = cache
        self._gen = 0
        self.result: dict[str, Any] | None = None
        self.finished.connect(self._reap)

    def _reap(self) -> None:
        """Same contract as :meth:`TodoWorker._reap`."""
        try:
            self.wait(10000)
        except RuntimeError:
            pass
        _LIVE_WORKERS.discard(self)
        try:
            self.deleteLater()
        except RuntimeError:
            pass

    def run(self) -> None:
        # Red de seguridad (re-auditoría NEW-1): pase lo que pase en
        # _run_sync (p. ej. load_safe() lanzando OSError del lock), el
        # worker SIEMPRE emite succeeded o failed — sin señal, la
        # pestaña quedaba con _sync_loading=True para siempre.
        try:
            self._run_sync()
        except Exception as exc:  # noqa: BLE001 - jamás morir sin señal
            self.result = {
                "error": f"No se pudo consultar OpenCode: {exc}",
                "status": {"available": False, "reason": "error"},
                "cached": None,
            }
            try:
                self.failed.emit()
            except RuntimeError:
                pass

    def _run_sync(self) -> None:
        from core import opencode_source

        try:
            sessions, status = opencode_source.collect()
        except Exception as exc:  # never crash the thread on UI's behalf  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/opencode_tab.py:_run_sync fallo ignorado: %r", exc)
            self.result = {
                "error": f"No se pudo consultar OpenCode: {exc}",
                "status": {"available": False, "reason": "error"},
                "cached": None,
            }
            self.failed.emit()
            return
        error = status.get("warning") if isinstance(status, dict) else None
        if sessions or (isinstance(status, dict)
                         and status.get("complete_inventory")):
            try:
                self._cache.sync_from_source(
                    sessions,
                    prune_missing=bool(status.get("complete_inventory")),
                )
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/opencode_tab.py:_run_sync fallo ignorado: %r", exc)
                if not error:
                    error = f"No se pudo guardar la caché OpenCode: {exc}"
        cached, cache_error = self._cache.load_safe()
        if cache_error and not error:
            error = cache_error
        self.result = {"error": error, "status": status, "cached": cached}
        self.succeeded.emit()


def group_todos(
    todos: list[dict[str, Any]],
) -> list[tuple[str, list[dict[str, Any]]]]:
    """Group todo records by state for the detail view (pure, testable).

    Order: in progress, pending, completed, then any other state (kept
    verbatim, never remapped). Empty groups are omitted.
    """
    buckets: dict[str, list[dict[str, Any]]] = {}
    for todo in todos:
        if not isinstance(todo, dict):
            continue
        status = str(todo.get("status") or "").strip()
        key = status if status in (
            "in_progress", "pending", "completed") else _OTHER_GROUP_KEY
        buckets.setdefault(key, []).append(todo)
    ordered: list[tuple[str, list[dict[str, Any]]]] = []
    for status, caption in _DETAIL_GROUPS:
        if buckets.get(status):
            ordered.append((caption, buckets[status]))
    if buckets.get(_OTHER_GROUP_KEY):
        ordered.append(
            (_OTHER_GROUP_CAPTION, buckets[_OTHER_GROUP_KEY]))
    return ordered


class OpencodeTab(QWidget):
    """Sessions list (left) + selected session todo breakdown (right)."""

    unread_changed = Signal(int)

    def __init__(
        self,
        config: dict[str, Any] | None = None,
        manager: Any | None = None,  # accepted for compatibility; the
        # manual registry is no longer displayed (core infra untouched).
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.config = config if isinstance(config, dict) else {}
        self._opencode_cache = OpencodeCache()
        self._opencode_sessions: dict[str, dict[str, Any]] = {}
        self._opencode_status: dict[str, Any] = {"available": None}
        self._opencode_error: str | None = None
        self._opencode_last_sync_attempt = 0.0
        self._opencode_seen = False
        # Detail state.
        self._selected_id: str | None = None
        self._todo_cache: dict[str, tuple[Any, dict[str, Any]]] = {}
        # Session id -> (exact count, truncated) or None when unknown.
        # The truncated flag is kept alongside the count so the list
        # never presents a capped "500" as an exact total ("500+").
        self._todo_totals: dict[str, tuple[int, bool] | None] = {}
        self._todo_worker: TodoWorker | None = None
        # Consumo de suscripción Go (Fase 2.1, independiente de sesiones).
        # Solo porcentajes y marcas de tiempo; jamás credenciales.
        self._usage_snapshot: dict[str, Any] | None = None
        self._usage_error: tuple[str, str] | None = None
        self._usage_loading = False
        self._usage_worker: UsageWorker | None = None
        self._usage_last_attempt = 0.0
        self._usage_gen = 0
        # Sync de sesiones en fondo (SyncWorker): collect()+cache fuera
        # del hilo GUI; generation counter como en todo/usage.
        self._sync_worker: SyncWorker | None = None
        self._sync_loading = False
        self._sync_gen = 0
        self._retired_sync_workers: list[SyncWorker] = []
        self._usage_narrow = False
        self._retired_usage_workers: list[UsageWorker] = []
        # Retired workers: dropping the last Python reference destroys
        # the C++ QThread immediately (shiboken ownership), even mid
        # ``run()``. A worker therefore stays referenced here until it
        # has really stopped; only stopped workers are ever released.
        # The list holds a handful of recent workers at most, never
        # permanently, and pruning only ever drops fully stopped ones.
        self._retired_workers: list[TodoWorker] = []
        self._todo_gen = 0
        self._rendered_groups: list[tuple[str, list[str]]] = []
        self._build_ui()

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    def start(self) -> None:
        self._load_opencode_cache()

    def showEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().showEvent(event)
        if self._opencode_seen:
            return
        self._opencode_seen = True
        self._refresh_opencode()
        self._maybe_fetch_usage()

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        narrow = self.width() < 840
        orientation = Qt.Orientation.Vertical if narrow \
            else Qt.Orientation.Horizontal
        if self.splitter.orientation() != orientation:
            self.splitter.setOrientation(orientation)
        self._reflow_usage_secondary(self.width() < 760)

    def cleanup(self) -> None:
        # Barrera de apagado: primero se descartan los workers activos a
        # retirados (conservando su referencia fuerte) y después se
        # unen todos los retirados. Así ningún QThread queda en marcha
        # sin dueño al destruir el entorno Qt.
        #
        # Justificación de la cota: TodoWorker.run() solo ejecuta
        # lecturas SQLite acotadas (sin red ni GUI) y nunca espera al
        # hilo de interfaz, así que la unión no puede interbloquearse
        # y en la práctica retorna de inmediato. Consumo está acotado
        # por su timeout de red y el sync por los de collect() (CLI
        # 60 s); ninguno se destruye en marcha: si el presupuesto se
        # agota, el registro global retiene la referencia y _reap
        # une/libera al llegar ``finished``.
        #
        # Nunca se usa terminate() ni se libera un hilo en ejecución.
        self._discard_todo_worker()
        self._discard_usage_worker()
        self._discard_sync_worker()
        # Deadline COMPARTIDO (NEW-2, re-auditoría): antes eran 2000 ms
        # secuenciales por lista (hasta ~6 s arbitrarios) y el sync de
        # 60 s ni siquiera llegaba a la cola. Ahora un presupuesto
        # total de 5 s, gastado primero en los workers de sync (los de
        # trabajo legítimamente largo), con petición de interrupción
        # cooperativa. Si expira, la referencia del registro global
        # (_LIVE_WORKERS) retiene el hilo y _reap lo une/libera al
        # llegar ``finished``; la caché es atómica, sin pérdida.
        import time as _time

        deadline = _time.monotonic() + 5.0
        ordered = (
            list(self._retired_sync_workers)
            + list(self._retired_usage_workers)
            + list(self._retired_workers)
        )
        for worker in ordered:
            try:
                if worker.isRunning():
                    try:
                        worker.requestInterruption()
                    except RuntimeError:
                        pass
                    remaining_ms = int(max(0.0, deadline - _time.monotonic()) * 1000)
                    if remaining_ms > 0:
                        worker.wait(remaining_ms)
            except RuntimeError:
                pass
        self._prune_retired_workers()
        self._prune_retired_usage_workers()
        self._prune_retired_sync_workers()

    def mark_seen(self) -> None:
        """Compatibility hook: the manual-task badge source is gone."""
        self.unread_changed.emit(0)

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 16, 16, 16)
        outer.setSpacing(12)

        # 1. Consumo de suscripción OpenCode: primer bloque visible.
        outer.addWidget(self._build_usage_section())

        # 2. Cabecera de OpenCode.
        header = QHBoxLayout()
        header.setSpacing(12)
        titles = QVBoxLayout()
        titles.setSpacing(2)
        heading = QLabel("OpenCode")
        heading.setObjectName("heading")
        subtitle = QLabel("Sesiones y desglose de tareas internas")
        subtitle.setObjectName("subheading")
        titles.addWidget(heading)
        titles.addWidget(subtitle)
        header.addLayout(titles)
        header.addStretch(1)
        outer.addLayout(header)

        # 3. Estado y sincronización.
        status_row = QHBoxLayout()
        status_row.setSpacing(8)
        self.status_label = QLabel("OpenCode: comprobando…")
        self.status_label.setObjectName("statusLine")
        self.status_label.setProperty("state", "unknown")
        self.status_label.setWordWrap(True)
        status_row.addWidget(self.status_label)
        status_row.addStretch(1)
        self.refresh_button = QPushButton("Sincronizar")
        self.refresh_button.clicked.connect(
            lambda: self._refresh_opencode(manual=True))
        status_row.addWidget(self.refresh_button)
        outer.addLayout(status_row)

        # 4. Filtros, sesiones y desglose (comportamiento intacto).
        filters = QHBoxLayout()
        filters.setSpacing(8)
        self.project_filter = QComboBox()
        self.project_filter.setToolTip("Proyecto")
        self.project_filter.addItem("Todos los proyectos", None)
        self.project_filter.currentIndexChanged.connect(
            self._render_sessions)
        filters.addWidget(self.project_filter)
        self.period_filter = QComboBox()
        self.period_filter.setToolTip("Periodo")
        self.period_filter.addItem("Últimos 7 días", 7)
        self.period_filter.addItem("Últimos 30 días", 30)
        self.period_filter.addItem("Todo el historial", None)
        self.period_filter.currentIndexChanged.connect(
            self._render_sessions)
        filters.addWidget(self.period_filter)
        filters.addStretch(1)
        outer.addLayout(filters)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setObjectName("opencodeSplit")
        self.splitter.addWidget(self._build_sessions_pane())
        self.splitter.addWidget(self._build_detail_pane())
        self.splitter.setStretchFactor(0, 3)
        self.splitter.setStretchFactor(1, 2)
        self.splitter.setSizes([560, 380])
        outer.addWidget(self.splitter, 1)

        self.count_label = QLabel("")
        self.count_label.setObjectName("muted")
        outer.addWidget(self.count_label)

    def _build_sessions_pane(self) -> QWidget:
        pane = QWidget()
        layout = QVBoxLayout(pane)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.sessions_table = QTableWidget(0, len(SESSION_HEADERS))
        self.sessions_table.setObjectName("opencodeSessions")
        self.sessions_table.setHorizontalHeaderLabels(SESSION_HEADERS)
        self.sessions_table.verticalHeader().setVisible(False)
        self.sessions_table.verticalHeader().setDefaultSectionSize(34)
        self.sessions_table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers)
        self.sessions_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows)
        self.sessions_table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection)
        self.sessions_table.setAlternatingRowColors(True)
        self.sessions_table.setShowGrid(False)
        self.sessions_table.setWordWrap(False)
        self.sessions_table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.sessions_table.setMinimumWidth(260)
        self.sessions_table.itemSelectionChanged.connect(
            self._on_session_selected)
        header = self.sessions_table.horizontalHeader()
        header.setHighlightSections(False)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.sessions_table.setColumnWidth(0, 100)
        self.sessions_table.setColumnWidth(2, 130)
        self.sessions_table.setColumnWidth(3, 140)
        self.sessions_table.setColumnWidth(4, 70)
        self.sessions_table.setSortingEnabled(True)
        header.setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        layout.addWidget(self.sessions_table, 1)
        return pane

    def _build_detail_pane(self) -> QWidget:
        pane = QWidget()
        layout = QVBoxLayout(pane)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.detail_title = QLabel("Selecciona una sesión")
        self.detail_title.setObjectName("detailTitle")
        self.detail_title.setWordWrap(True)
        layout.addWidget(self.detail_title)
        self.detail_meta = QLabel("")
        self.detail_meta.setObjectName("detailMeta")
        self.detail_meta.setWordWrap(True)
        layout.addWidget(self.detail_meta)
        self.detail_status = QLabel("")
        self.detail_status.setObjectName("detailStatus")
        self.detail_status.setWordWrap(True)
        layout.addWidget(self.detail_status)
        self.detail_scroll = QScrollArea()
        self.detail_scroll.setWidgetResizable(True)
        self.detail_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.detail_body = QWidget()
        self.detail_layout = QVBoxLayout(self.detail_body)
        self.detail_layout.setContentsMargins(0, 0, 0, 0)
        self.detail_layout.setSpacing(4)
        self.detail_layout.addStretch(1)
        self.detail_scroll.setWidget(self.detail_body)
        layout.addWidget(self.detail_scroll, 1)
        self._show_detail_placeholder(
            "Selecciona una sesión",
            "Elige una sesión de la lista para ver sus tareas internas.")
        return pane

    # ------------------------------------------------------------------
    # Subscription usage (Fase 2.1, R0): read-only remote query
    # ------------------------------------------------------------------
    def _build_usage_section(self) -> QWidget:
        """Panel de consumo de suscripción (tres ventanas Go).

        Monthly is a full-width hero card with a circular gauge; weekly
        and 5-hour rolling are compact secondary cards side by side
        (stacked on narrow widths). Reuses
        :class:`ui.tasks_components.UsageMeter` for all three windows and
        keeps the legend swatches and footer labels intact.
        """
        from core.opencode_usage import WINDOW_KEYS, WINDOW_LABELS

        scope_text = (
            "Solo porcentajes y vencimientos reportados por OpenCode; "
            "sin datos por sesión ni estimaciones. "
            "«No disponible» = esa ventana no informó datos."
        )

        group = QGroupBox("Consumo de suscripción OpenCode")
        group.setObjectName("usagePanel")
        layout = QVBoxLayout(group)
        layout.setContentsMargins(16, 14, 16, 16)
        layout.setSpacing(12)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(8)
        self.usage_plan_label = QLabel("")
        self.usage_plan_label.setObjectName("usagePlanPill")
        self.usage_plan_label.setVisible(False)
        header.addWidget(self.usage_plan_label)
        header.addStretch(1)

        consumed_swatch = QFrame()
        consumed_swatch.setObjectName("usageSwatchConsumed")
        consumed_swatch.setFixedSize(12, 12)
        header.addWidget(consumed_swatch)
        consumed_label = QLabel("Consumido")
        consumed_label.setObjectName("usageLegend")
        header.addWidget(consumed_label)
        header.addSpacing(10)
        available_swatch = QFrame()
        available_swatch.setObjectName("usageSwatchAvailable")
        available_swatch.setFixedSize(12, 12)
        header.addWidget(available_swatch)
        available_label = QLabel("Disponible")
        available_label.setObjectName("usageLegend")
        header.addWidget(available_label)
        header.addSpacing(8)

        self.usage_info_button = QPushButton("i")
        self.usage_info_button.setObjectName("usageInfoButton")
        self.usage_info_button.setFixedSize(24, 24)
        self.usage_info_button.setToolTip(scope_text)
        self.usage_info_button.setAccessibleName(
            "Alcance de los datos de consumo")
        self.usage_info_button.setAccessibleDescription(scope_text)
        header.addWidget(self.usage_info_button)

        self.usage_refresh_button = QPushButton("Actualizar consumo")
        self.usage_refresh_button.setObjectName("usageRefreshButton")
        self.usage_refresh_button.clicked.connect(self._fetch_usage)
        header.addWidget(self.usage_refresh_button)
        layout.addLayout(header)

        self.usage_updated_label = QLabel("Sin datos de consumo.")
        self.usage_updated_label.setObjectName("muted")
        self.usage_updated_label.setWordWrap(True)
        layout.addWidget(self.usage_updated_label)

        self._usage_meters: dict[str, UsageMeter] = {}
        for key in WINDOW_KEYS:
            meter = UsageMeter(
                WINDOW_LABELS[key], hero=(key == "monthly"))
            meter.setSizePolicy(
                QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            self._usage_meters[key] = meter

        hero = self._usage_meters.get("monthly")
        if hero is not None:
            layout.addWidget(hero)

        self._usage_secondary_grid = QGridLayout()
        self._usage_secondary_grid.setContentsMargins(0, 0, 0, 0)
        self._usage_secondary_grid.setHorizontalSpacing(10)
        self._usage_secondary_grid.setVerticalSpacing(10)
        weekly = self._usage_meters.get("weekly")
        rolling = self._usage_meters.get("rolling")
        if weekly is not None:
            self._usage_secondary_grid.addWidget(weekly, 0, 0)
        if rolling is not None:
            self._usage_secondary_grid.addWidget(rolling, 0, 1)
        self._usage_secondary_grid.setColumnStretch(0, 1)
        self._usage_secondary_grid.setColumnStretch(1, 1)
        layout.addLayout(self._usage_secondary_grid)

        self.usage_group = group
        self._render_usage()
        return group

    def _reflow_usage_secondary(self, narrow: bool) -> None:
        grid = getattr(self, "_usage_secondary_grid", None)
        if grid is None or narrow == self._usage_narrow:
            return
        weekly = self._usage_meters.get("weekly")
        rolling = self._usage_meters.get("rolling")
        if weekly is None or rolling is None:
            return
        self._usage_narrow = narrow
        grid.removeWidget(weekly)
        grid.removeWidget(rolling)
        grid.addWidget(weekly, 0, 0)
        if narrow:
            grid.addWidget(rolling, 1, 0)
            grid.setColumnStretch(0, 1)
            grid.setColumnStretch(1, 0)
        else:
            grid.addWidget(rolling, 0, 1)
            grid.setColumnStretch(0, 1)
            grid.setColumnStretch(1, 1)

    def _usage_worker_alive(self) -> bool:
        worker = self._usage_worker
        try:
            return worker is not None and worker.isRunning()
        except RuntimeError:
            return False

    def _maybe_fetch_usage(self) -> None:
        """Throttled automatic usage query when entering Actividad."""
        import time

        if not self._opencode_seen or self._usage_loading:
            return
        if self._usage_worker_alive():
            return
        now = time.monotonic()
        if now - self._usage_last_attempt < USAGE_AUTO_SYNC_SECONDS:
            return
        self._fetch_usage()

    def _fetch_usage(self) -> None:
        """Start a usage query (manual entry point, bypasses throttle).

        When no Go credential exists no network attempt is made: the
        informative state is rendered directly. Otherwise a parentless
        :class:`UsageWorker` runs the query off the GUI thread.
        """
        import time

        from core import opencode_usage

        if self._usage_loading or self._usage_worker_alive():
            return
        if opencode_usage.load_go_key() is None:
            self._usage_loading = False
            self._usage_error = (
                "no_credential",
                "No se encontró credencial de OpenCode Go.",
            )
            self._render_usage()
            return
        self._usage_gen += 1
        self._discard_usage_worker(keep_gen=True)
        self._usage_last_attempt = time.monotonic()
        self._usage_loading = True
        self._render_usage()
        worker = UsageWorker()
        worker._gen = self._usage_gen
        worker.succeeded.connect(self._on_usage_succeeded)
        worker.failed.connect(self._on_usage_failed)
        self._usage_worker = worker
        # Strong process-wide reference from birth: if the view is
        # destroyed mid-query, dropping the tab must not take a running
        # thread down with it. Released in _reap once joined.
        _LIVE_WORKERS.add(worker)
        self._prune_retired_usage_workers()
        worker.start()

    def _discard_usage_worker(self, keep_gen: bool = False) -> None:
        """Detach the live usage worker and invalidate its generation.

        Same contract as :meth:`_discard_todo_worker`: the generation
        bump is what suppresses stale results; the worker itself is
        never touched (no ``disconnect()`` on a possibly running
        thread, no ``deleteLater()``, no unbounded ``wait()``). The
        reference is retired instead of dropped so a running QThread is
        never destroyed, and Qt auto-disconnects the slots if the view
        is destroyed first.
        """
        if not keep_gen:
            self._usage_gen += 1
        worker, self._usage_worker = self._usage_worker, None
        if worker is not None:
            self._retired_usage_workers.append(worker)
            _LIVE_WORKERS.add(worker)
        self._prune_retired_usage_workers()

    def _prune_retired_usage_workers(self) -> None:
        """Release retired usage workers that already stopped for good."""
        alive: list[UsageWorker] = []
        for worker in self._retired_usage_workers:
            try:
                if worker.isRunning():
                    alive.append(worker)
            except RuntimeError:
                pass
        self._retired_usage_workers = alive

    def _is_current_usage_worker(self) -> bool:
        worker = self.sender()
        if worker is None or getattr(worker, "_gen", None) \
                != self._usage_gen:
            return False
        return worker is self._usage_worker

    def _on_usage_succeeded(self, snapshot: dict[str, Any]) -> None:
        if not self._is_current_usage_worker():
            return
        self._usage_worker = None
        self._usage_snapshot = snapshot if isinstance(snapshot, dict) \
            else None
        self._usage_error = None
        self._usage_loading = False
        self._render_usage()

    def _on_usage_failed(self, kind: str, message: str) -> None:
        if not self._is_current_usage_worker():
            return
        self._usage_worker = None
        # The previous snapshot (if any) is kept: indicators stay
        # visible and the footer warns the data is stale instead of
        # presenting old figures as current.
        self._usage_error = (str(kind), str(message))
        self._usage_loading = False
        self._render_usage()

    def _render_usage(self) -> None:
        from core.opencode_usage import WINDOW_KEYS

        snapshot = self._usage_snapshot
        error = self._usage_error
        windows = snapshot.get("windows") if isinstance(snapshot, dict) \
            else None
        for key in WINDOW_KEYS:
            meter = self._usage_meters[key]
            window = windows.get(key) if isinstance(windows, dict) else None
            if not isinstance(window, dict):
                meter.set_values(None)
                continue
            used = window.get("used")
            remaining = window.get("remaining")
            if not isinstance(used, int) or isinstance(used, bool):
                meter.set_values(None)
                continue
            if not isinstance(remaining, int) or \
                    isinstance(remaining, bool):
                remaining = None
            resets_at = window.get("resets_at")
            moment = parse_timestamp(resets_at) \
                if isinstance(resets_at, str) else None
            reset_text = self._format_reset_text(moment)
            status = window.get("status")
            meter.set_values(
                used, remaining, reset_text,
                status if isinstance(status, str) else "ok")

        if isinstance(snapshot, dict):
            plan = snapshot.get("plan") or "OpenCode Go"
            self.usage_plan_label.setText(f"Plan: {plan}")
            self.usage_plan_label.setVisible(True)
            fetched = parse_timestamp(snapshot.get("fetched_at")) \
                if isinstance(snapshot.get("fetched_at"), str) else None
            if fetched is None:
                self.usage_updated_label.setText("Datos de consumo.")
            else:
                stamp = fetched.astimezone().strftime("%d/%m/%Y %H:%M:%S")
                self.usage_updated_label.setText(
                    f"Última actualización correcta: {stamp}")
        else:
            self.usage_plan_label.setText("")
            self.usage_plan_label.setVisible(False)

        try:
            self.usage_refresh_button.setEnabled(not self._usage_loading)
        except RuntimeError:
            pass
        if self._usage_loading:
            try:
                self.usage_updated_label.setText("Cargando consumo…")
            except RuntimeError:
                pass
            return
        if error is not None and snapshot is None:
            try:
                self.usage_updated_label.setText(
                    self._usage_error_text(error))
            except RuntimeError:
                pass
        elif error is not None:
            try:
                base = self.usage_updated_label.text()
                self.usage_updated_label.setText(
                    f"{base} — datos antiguos "
                    f"({self._usage_error_text(error)})")
            except RuntimeError:
                pass

    @staticmethod
    def _format_reset_text(moment: datetime | None) -> str:
        """Exact local reset stamp plus a human countdown when future."""
        if moment is None:
            return ""
        stamp = moment.astimezone().strftime("%d/%m/%Y %H:%M")
        try:
            remaining = moment - datetime.now(timezone.utc)
        except TypeError:
            return stamp
        seconds = int(remaining.total_seconds())
        if seconds <= 0:
            return stamp
        days, rem = divmod(seconds, 86400)
        hours, rem = divmod(rem, 3600)
        minutes = rem // 60
        if days >= 1:
            delta = f"{days} d {hours} h"
        elif hours >= 1:
            delta = f"{hours} h {minutes} min"
        else:
            delta = f"{max(1, minutes)} min"
        return f"{stamp} · en {delta}"

    @staticmethod
    def _usage_error_text(error: tuple[str, str]) -> str:
        kind, message = error
        if kind == "no_credential":
            return ("Sin credencial de OpenCode Go configurada; "
                    "no se realizó ninguna consulta.")
        if kind == "forbidden":
            return ("Plan o proveedor no compatible: la credencial no "
                    "tiene suscripción Go asociada.")
        if kind == "auth":
            return "Error de autenticación al consultar el consumo (401)."
        if kind == "network":
            return "Sin conexión al servicio de consumo."
        if kind == "server":
            return f"El servicio de consumo falló ({message})."
        if kind == "format":
            return "Respuesta de consumo incompleta o inválida."
        return message or "No se pudo actualizar el consumo."

    # ------------------------------------------------------------------
    # Sessions: sync, filter, render
    # ------------------------------------------------------------------
    def _load_opencode_cache(self) -> None:
        sessions, error = self._opencode_cache.load_safe()
        self._opencode_sessions = sessions
        if error:
            self._opencode_error = error
        self._render_sessions()

    def _refresh_opencode(self, manual: bool = False) -> None:
        """Start a background sync (SyncWorker); never blocks the GUI.

        El throttle y la semántica son los mismos de siempre; solo cambia
        el hilo: collect()+sync+load corren en :class:`SyncWorker` y los
        slots ``_on_sync_*`` aplican el resultado en el hilo GUI.
        """
        import time

        if not manual:
            if not self._opencode_seen:
                return
            now = time.monotonic()
            if now - self._opencode_last_sync_attempt \
                    < OPENCODE_AUTO_SYNC_SECONDS:
                return
        if self._sync_loading or self._sync_worker is not None:
            return
        self._opencode_last_sync_attempt = time.monotonic()
        self._sync_gen += 1
        self._discard_sync_worker(keep_gen=True)
        self._sync_loading = True
        self.refresh_button.setEnabled(False)
        self.status_label.setText("OpenCode: sincronizando…")
        worker = SyncWorker(self._opencode_cache)
        worker._gen = self._sync_gen
        worker.succeeded.connect(self._on_sync_succeeded)
        worker.failed.connect(self._on_sync_failed)
        self._sync_worker = worker
        # Strong process-wide reference from birth (mirrors TodoWorker):
        # destroying the view mid-sync must not destroy a running thread.
        _LIVE_WORKERS.add(worker)
        self._prune_retired_sync_workers()
        worker.start()

    def _discard_sync_worker(self, keep_gen: bool = False) -> None:
        """Detach the live sync worker. Same contract as usage/todo."""
        if not keep_gen:
            self._sync_gen += 1
        worker, self._sync_worker = self._sync_worker, None
        if worker is not None:
            self._retired_sync_workers.append(worker)
            _LIVE_WORKERS.add(worker)
        self._prune_retired_sync_workers()

    def _prune_retired_sync_workers(self) -> None:
        """Release retired sync workers that already stopped for good."""
        alive: list[SyncWorker] = []
        for worker in self._retired_sync_workers:
            try:
                if worker.isRunning():
                    alive.append(worker)
            except RuntimeError:
                pass
        self._retired_sync_workers = alive

    def _is_current_sync_worker(self) -> bool:
        worker = self.sender()
        if worker is None or getattr(worker, "_gen", None) \
                != self._sync_gen:
            return False
        return worker is self._sync_worker

    def _on_sync_failed(self) -> None:
        if not self._is_current_sync_worker():
            return
        worker, self._sync_worker = self._sync_worker, None
        self._sync_loading = False
        result = worker.result if worker is not None else None
        if isinstance(result, dict) and result.get("error"):
            self._opencode_error = str(result["error"])
        else:  # pragma: no cover - defensive
            self._opencode_error = "No se pudo consultar OpenCode."
        self._opencode_status = {"available": False, "reason": "error"}
        self.refresh_button.setEnabled(True)
        self._render_sessions()

    def _on_sync_succeeded(self) -> None:
        if not self._is_current_sync_worker():
            return
        worker, self._sync_worker = self._sync_worker, None
        self._sync_loading = False
        self.refresh_button.setEnabled(True)
        result = worker.result if worker is not None else None
        if not isinstance(result, dict) \
                or not isinstance(result.get("cached"), dict):
            # Contrato roto del worker: degradar como error, sin romper.
            self._opencode_error = "No se pudo consultar OpenCode."
            self._opencode_status = {"available": False, "reason": "error"}
            self._render_sessions()
            return
        status = result.get("status")
        self._opencode_status = status if isinstance(status, dict) \
            else {"available": False, "reason": "error"}
        self._opencode_error = result.get("error") \
            or self._opencode_status.get("warning")
        cached = result["cached"]
        self._opencode_sessions = cached
        self._invalidate_stale_todos(cached)
        if self._selected_id is not None \
                and self._selected_id not in cached:
            # The selected session was purged upstream: no ghost detail,
            # no extra query; a late worker result stays ignored because
            # the selection guard no longer matches.
            self._selected_id = None
            self._discard_todo_worker()
            self._show_detail_placeholder(
                "Sesión no disponible",
                "La sesión seleccionada ya no está en la caché.")
        self._render_sessions()

    def _invalidate_stale_todos(
        self, sessions: dict[str, dict[str, Any]],
    ) -> None:
        """Drop cached todos/totals that a sync made outdated.

        Entries whose session vanished are removed; entries whose
        ``updated_at`` changed keep no total (rendered as "—") until the
        session is selected again — which refetches on demand. Sessions
        that did not change keep their cache: no queries for all
        sessions, ever.
        """
        for session_id in list(self._todo_cache):
            current = sessions.get(session_id)
            if current is None:
                self._todo_cache.pop(session_id, None)
                self._todo_totals.pop(session_id, None)
            elif current.get("updated_at") != \
                    self._todo_cache[session_id][0]:
                self._todo_cache.pop(session_id, None)
                self._todo_totals[session_id] = None

    def _filtered_sessions(self) -> list[dict[str, Any]]:
        from core import opencode_source

        sessions = list(self._opencode_sessions.values())
        days = self.period_filter.currentData()
        project = self.project_filter.currentData()
        filtered = opencode_source.filter_sessions(
            sessions, days=days, project=project)

        def sort_key(item: dict[str, Any]) -> float:
            moment = parse_timestamp(item.get("updated_at"))
            return -(moment.timestamp() if moment else 0.0)

        return sorted(filtered, key=sort_key)

    def _populate_project_filter(self) -> None:
        projects = sorted(
            {str(s.get("project") or "") for s in
             self._opencode_sessions.values() if s.get("project")})
        current = self.project_filter.currentData()
        self.project_filter.blockSignals(True)
        try:
            self.project_filter.clear()
            self.project_filter.addItem("Todos los proyectos", None)
            for project in projects:
                self.project_filter.addItem(project, project)
            if current in projects:
                index = self.project_filter.findData(current)
                if index >= 0:
                    self.project_filter.setCurrentIndex(index)
        finally:
            self.project_filter.blockSignals(False)

    def _render_sessions(self) -> None:
        status = self._opencode_status or {}
        available = status.get("available")
        if available is False:
            reason = status.get("reason")
            if reason == "not_installed":
                text = "OpenCode no detectado en este equipo."
            else:
                text = "OpenCode no disponible; últimos datos guardados."
        elif available is True:
            if status.get("reason") == "cli_missing_db_only":
                text = ("OpenCode (datos locales): CLI no encontrado "
                        "en el PATH de DevHub; mostrando sesiones "
                        "de la base local.")
            else:
                parts = ["OpenCode disponible"]
                if status.get("version"):
                    parts.append(f"v{status['version']}")
                synced = self._opencode_cache.synced_at()
                if synced:
                    parts.append(f"sincronizado {synced}")
                text = " · ".join(parts)
        else:
            text = "OpenCode: comprobando…"
        if self._opencode_error:
            text += f" — Aviso: {self._opencode_error}"
        self.status_label.setText(text)
        # Visual-only state for QSS (``#statusLine[state=…]``): derived
        # from the same ``available``/error values above; the text and
        # its logic stay untouched.
        if available is False or (self._opencode_error and available is None):
            state = "error"
        elif available is True and self._opencode_error:
            state = "warn"
        elif available is True:
            state = "ok"
        else:
            state = "unknown"
        self._apply_visual_state(self.status_label, "state", state)

        self._populate_project_filter()
        visible = self._filtered_sessions()

        table = self.sessions_table
        table.setUpdatesEnabled(False)
        table.blockSignals(True)
        table.setSortingEnabled(False)
        try:
            table.setRowCount(0)
            for session in visible[:SESSION_ROW_LIMIT]:
                self._append_session_row(session)
        finally:
            table.setSortingEnabled(True)
            table.blockSignals(False)
            table.setUpdatesEnabled(True)

        total = len(self._opencode_sessions)
        if not total:
            self.count_label.setText("Sin sesiones OpenCode guardadas.")
        elif len(visible) > SESSION_ROW_LIMIT:
            self.count_label.setText(
                f"Mostrando {SESSION_ROW_LIMIT} de {len(visible)} sesiones "
                f"(total en caché: {total}).")
        else:
            self.count_label.setText(
                f"{len(visible)} de {total} sesiones OpenCode.")

        # Keep the selection across refreshes when still visible.
        if self._selected_id is not None:
            self._select_row(self._selected_id)

    def _append_session_row(self, session: dict[str, Any]) -> None:
        row = self.sessions_table.rowCount()
        self.sessions_table.insertRow(row)
        right = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        title = str(session.get("title") or PLACEHOLDER)
        title_item = QTableWidgetItem(title)
        title_item.setToolTip(
            f"{title}\nID: {session.get('id') or PLACEHOLDER}")
        title_item.setData(
            Qt.ItemDataRole.UserRole, session.get("id"))
        model_text = str(session.get("model_id") or PLACEHOLDER)
        todos_text = self._todo_total_text(session.get("id"))
        values = [
            self._cell(self._format_clock(session.get("updated_at")),
                       alignment=right),
            title_item,
            self._cell(str(session.get("project") or PLACEHOLDER)),
            self._cell(model_text),
            self._cell(todos_text, alignment=right),
        ]
        for column, item in enumerate(values):
            self.sessions_table.setItem(row, column, item)

    def _select_row(self, session_id: str) -> bool:
        table = self.sessions_table
        for row in range(table.rowCount()):
            item = table.item(row, 1)
            if item is None:
                continue
            if str(item.data(Qt.ItemDataRole.UserRole)) == session_id:
                if table.currentRow() != row:
                    table.blockSignals(True)
                    try:
                        table.selectRow(row)
                    finally:
                        table.blockSignals(False)
                return True
        return False

    def _selected_session_id(self) -> str | None:
        row = self.sessions_table.currentRow()
        if row < 0:
            return None
        item = self.sessions_table.item(row, 1)
        if item is None:
            return None
        value = item.data(Qt.ItemDataRole.UserRole)
        return str(value) if value else None

    # ------------------------------------------------------------------
    # Selection + todo detail
    # ------------------------------------------------------------------
    def _on_session_selected(self) -> None:
        session_id = self._selected_session_id()
        if not session_id:
            return
        if session_id == self._selected_id:
            return
        self._selected_id = session_id
        self._show_session_detail(session_id)

    def _show_session_detail(self, session_id: str) -> None:
        session = self._opencode_sessions.get(session_id)
        if session is None:
            self._selected_id = None
            self._show_detail_placeholder(
                "Sesión no disponible",
                "La sesión seleccionada ya no está en la caché.")
            return
        cached = self._todo_cache.get(session_id)
        if cached is not None and cached[0] == session.get("updated_at"):
            self._render_todo_result(session, cached[1])
            return
        self._render_detail_header(session)
        self._render_todos_loading()
        db_path = (self._opencode_status or {}).get("db_path")
        if not db_path:
            # N1 (re-auditoría): NUNCA el subprocess `opencode db path`
            # (≤15 s) en el hilo GUI. Primero la ruta convencional
            # (stat barato, sin subprocess); si tampoco, se dispara el
            # sync asíncrono (que sí resuelve db_path en collect()) y
            # se pide re-seleccionar — antes esta carrera no existía
            # porque el sync bloqueaba la ventana al abrir la pestaña.
            try:
                from core import opencode_source

                fallback = opencode_source.default_db_path()
                if fallback.is_file():
                    db_path = str(fallback)
                    if isinstance(self._opencode_status, dict):
                        self._opencode_status["db_path"] = db_path
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/opencode_tab.py:_show_session_detail fallo ignorado: %r", exc)
                db_path = None
        if not db_path:
            self._refresh_opencode(manual=True)
            self._todo_totals.pop(session_id, None)
            self._render_todos_unavailable(
                "Base de datos de OpenCode no localizada todavía; "
                "sincronizando… vuelve a seleccionar la sesión.")
            self._render_sessions_todo_column()
            return
        self._fetch_todos(session_id, db_path)

    def _fetch_todos(self, session_id: str, db_path: str) -> None:
        from core import opencode_source

        self._todo_gen += 1
        self._discard_todo_worker()
        worker = TodoWorker(
            db_path, session_id, opencode_source._MAX_DETAIL_TODOS)
        worker._gen = self._todo_gen
        worker.succeeded.connect(self._on_todos_succeeded)
        worker.failed.connect(self._on_todos_failed)
        self._todo_worker = worker
        # Strong process-wide reference from birth: if the view is
        # destroyed mid-load, dropping the tab must not take a running
        # thread down with it. Released in _reap once joined.
        _LIVE_WORKERS.add(worker)
        self._prune_retired_workers()
        worker.start()

    def _discard_todo_worker(self) -> None:
        """Detach the live worker and invalidate its generation.

        The generation bump is what suppresses stale results (see
        :meth:`_is_current_worker`); the worker itself is never
        touched: no ``disconnect()`` (racing the worker thread's own
        emission aborts the process), no ``deleteLater()``, no
        unbounded ``wait()``. The worker reference is retired instead
        of dropped, because releasing the last Python reference would
        destroy the C++ QThread immediately even mid-``run()``. The
        parentless worker reaps itself through ``finished -> _reap``
        (join, then delete), and Qt auto-disconnects the slots if the
        view is destroyed first.
        """
        self._todo_gen += 1
        worker, self._todo_worker = self._todo_worker, None
        if worker is not None:
            self._retired_workers.append(worker)
            # Process-wide reference: the tab (and its retired list)
            # may be garbage-collected while this thread still runs.
            _LIVE_WORKERS.add(worker)
        self._prune_retired_workers()

    def _prune_retired_workers(self) -> None:
        """Release retired workers that already stopped for good.

        Only fully stopped workers are released: destroying (or
        abandoning to shiboken) a running QThread aborts the process.
        A worker whose C++ object is already gone raises
        ``RuntimeError`` here and is simply forgotten.
        """
        alive: list[TodoWorker] = []
        for worker in self._retired_workers:
            try:
                if worker.isRunning():
                    alive.append(worker)
            except RuntimeError:
                pass
        self._retired_workers = alive

    def _todo_total_text(self, session_id: Any) -> str:
        """Column text: "—" unknown, exact number, or "500+" truncated."""
        total = self._todo_totals.get(session_id)
        if total is None:
            return PLACEHOLDER
        count, truncated = total
        if not isinstance(count, int) or isinstance(count, bool):
            return PLACEHOLDER
        return f"{count}+" if truncated else str(count)

    def _is_current_worker(self, session_id: str) -> bool:
        worker = self.sender()
        if worker is None or getattr(worker, "_gen", None) \
                != self._todo_gen:
            return False
        return session_id == self._selected_id

    def _on_todos_succeeded(
        self, session_id: str, result: dict[str, Any],
    ) -> None:
        if not self._is_current_worker(session_id):
            return
        self._todo_worker = None
        session = self._opencode_sessions.get(session_id)
        if session is None:
            # Purged while loading: honest placeholder instead of a
            # ghost detail or a stuck "Cargando tareas…"; no refetch.
            self._todo_totals.pop(session_id, None)
            self._show_detail_placeholder(
                "Sesión no disponible",
                "La sesión seleccionada ya no está en la caché.")
            self._render_sessions_todo_column()
            return
        self._todo_cache[session_id] = (
            session.get("updated_at"), result)
        if isinstance(result, dict) and result.get("available"):
            count = result.get("count")
            if not isinstance(count, int) or isinstance(count, bool):
                self._todo_totals.pop(session_id, None)
            else:
                self._todo_totals[session_id] = (
                    count, bool(result.get("truncated")))
        else:
            self._todo_totals.pop(session_id, None)
        self._render_todo_result(session, result)
        self._render_sessions_todo_column()

    def _on_todos_failed(self, session_id: str, kind: str) -> None:
        if not self._is_current_worker(session_id):
            return
        self._todo_worker = None
        self._todo_totals.pop(session_id, None)
        if kind == "not_found":
            self._render_todos_unavailable(
                "La sesión ya no está disponible.")
        else:
            self._render_todos_unavailable(
                "No se pudieron cargar las tareas de la sesión.")
        self._render_sessions_todo_column()

    def _render_sessions_todo_column(self) -> None:
        table = self.sessions_table
        table.blockSignals(True)
        try:
            for row in range(table.rowCount()):
                item = table.item(row, 1)
                if item is None:
                    continue
                session_id = item.data(Qt.ItemDataRole.UserRole)
                cell = table.item(row, 4)
                if cell is None:
                    continue
                cell.setText(self._todo_total_text(session_id))
        finally:
            table.blockSignals(False)

    # ------------------------------------------------------------------
    # Detail rendering
    # ------------------------------------------------------------------
    def _render_detail_header(self, session: dict[str, Any]) -> None:
        self.detail_title.setText(
            str(session.get("title") or "(sin título)"))
        meta = []
        if session.get("project"):
            meta.append(str(session["project"]))
        if session.get("model_id"):
            meta.append(str(session["model_id"]))
        moment = self._format_full(session.get("updated_at"))
        if moment != PLACEHOLDER:
            meta.append(f"actualizada {moment}")
        self.detail_meta.setText(" · ".join(meta))

    def _clear_detail_body(self) -> None:
        # Synchronous hide + detach: DeferredDelete delivery is not
        # guaranteed before the next paint/processEvents on every
        # platform, so merely calling deleteLater() could leave the old
        # placeholder painted underneath the new groups for a frame (or
        # longer offscreen). Hiding and unparenting removes it from the
        # visible hierarchy immediately; deleteLater() frees it later.
        self._rendered_groups = []
        layout = self.detail_layout
        while layout.count():
            child = layout.takeAt(0)
            widget = child.widget() if child is not None else None
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

    def _show_detail_placeholder(self, title: str, hint: str) -> None:
        self.detail_title.setText(title)
        self.detail_meta.setText("")
        self.detail_status.setText("")
        self._apply_visual_state(self.detail_status, "state", "")
        self._clear_detail_body()
        self.detail_layout.addWidget(EmptyState(title, hint))
        self.detail_layout.addStretch(1)

    def _render_todos_loading(self) -> None:
        self.detail_status.setText("Cargando tareas…")
        self._apply_visual_state(self.detail_status, "state", "loading")
        self._clear_detail_body()
        self.detail_layout.addStretch(1)

    def _render_todos_unavailable(self, reason: str) -> None:
        self.detail_status.setText("")
        self._apply_visual_state(self.detail_status, "state", "")
        self._clear_detail_body()
        self.detail_layout.addWidget(
            EmptyState("Tareas no disponibles", reason))
        self.detail_layout.addStretch(1)

    def _render_todo_result(
        self, session: dict[str, Any], result: dict[str, Any],
    ) -> None:
        self._render_detail_header(session)
        if not isinstance(result, dict) or not result.get("available"):
            reason = "No se pudieron cargar las tareas de la sesión."
            if isinstance(result, dict):
                key = result.get("reason")
                if key in _TODO_REASON_TEXT:
                    reason = ("Tareas no disponibles: "
                              + _TODO_REASON_TEXT[key])
            self._render_todos_unavailable(reason)
            return
        todos = result.get("todos") or []
        self.detail_status.setText("")
        self._apply_visual_state(self.detail_status, "state", "")
        self._clear_detail_body()
        if not todos:
            self.detail_layout.addWidget(EmptyState(
                "Sin tareas internas",
                "Esta sesión no registra tareas internas."))
            self.detail_layout.addStretch(1)
            return
        groups = group_todos(todos)
        for caption, items in groups:
            # Visual-only accent key for QSS; the caption text and the
            # grouping itself stay exactly as returned by group_todos.
            group_key = _GROUP_STYLE_KEYS.get(caption, "other")
            header = QLabel(f"{caption} ({len(items)})")
            header.setObjectName("todoGroup")
            header.setProperty("group", group_key)
            self.detail_layout.addWidget(header)
            texts = []
            for todo in items:
                content = str(todo.get("content")
                              or "(sin texto)").strip() or "(sin texto)"
                label = QLabel(content)
                label.setObjectName("todoItem")
                label.setProperty("group", group_key)
                # Contenido de tareas: texto no confiable, nunca rich-text.
                label.setTextFormat(Qt.TextFormat.PlainText)
                label.setWordWrap(True)
                label.setTextInteractionFlags(
                    Qt.TextInteractionFlag.TextSelectableByMouse)
                label.setToolTip(html.escape(self._todo_tooltip(todo)))
                self.detail_layout.addWidget(label)
                texts.append(content)
            self._rendered_groups.append((caption, texts))
        if result.get("truncated"):
            note = QLabel(_TODO_TRUNCATED_NOTE)
            note.setObjectName("muted")
            note.setWordWrap(True)
            self.detail_layout.addWidget(note)
        self.detail_layout.addStretch(1)

    @staticmethod
    def _todo_tooltip(todo: dict[str, Any]) -> str:
        parts = []
        status = str(todo.get("status") or "").strip()
        if status:
            parts.append(f"Estado: {status}")
        priority = str(todo.get("priority") or "").strip()
        if priority:
            parts.append(f"Prioridad: {priority}")
        parts.append(f"Posición: {todo.get('position')}")
        return "\n".join(parts)

    def _todo_items(self) -> dict[str, list[str]]:
        """Group caption -> visible todo contents (test helper)."""
        return dict(self._rendered_groups)

    # ------------------------------------------------------------------
    # Formatting helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _apply_visual_state(widget: QWidget, name: str, value: str) -> None:
        """Set a QSS dynamic property and repolish (visual only).

        Used for ``statusLine[state]``, ``detailStatus[state]``,
        ``todoGroup[group]`` and ``todoItem[group]``. Never affects
        text, data, signals or control flow; failures (e.g. a dead C++
        object during teardown) are silently ignored.
        """
        try:
            widget.setProperty(name, value)
            style = widget.style()
            style.unpolish(widget)
            style.polish(widget)
            widget.update()
        except RuntimeError:
            pass

    @staticmethod
    def _cell(
        text: str,
        alignment: Qt.AlignmentFlag = Qt.AlignmentFlag.AlignLeft
        | Qt.AlignmentFlag.AlignVCenter,
    ) -> QTableWidgetItem:
        item = QTableWidgetItem(str(text))
        item.setTextAlignment(alignment)
        return item

    @staticmethod
    def _format_clock(value: Any) -> str:
        moment = parse_timestamp(value)
        if moment is None:
            return PLACEHOLDER
        local = moment.astimezone()
        today = datetime.now().astimezone().date()
        if local.date() == today:
            return local.strftime("%H:%M:%S")
        return local.strftime("%d/%m %H:%M")

    @staticmethod
    def _format_full(value: Any) -> str:
        moment = parse_timestamp(value)
        if moment is None:
            return PLACEHOLDER
        return moment.astimezone().strftime("%d/%m/%Y %H:%M")
