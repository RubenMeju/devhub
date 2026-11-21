"""Activity tab: single OpenCode activity experience (Fases 2-3).

The tab shows one centred experience — the OpenCode sessions list
plus the selected session's internal ``todo`` breakdown — implemented in
:mod:`ui.opencode_tab`. This module keeps the historical ``TasksTab``
name as a compatibility wrapper (the visible navigation entry is
"Actividad" since Fase 3) so :mod:`ui.main_window`, tray, config
alignment and existing ``ui.tasks_tab.TasksTab`` patch targets keep
working unchanged.

The previous two-pane implementation (manual registry + OpenCode
section) was replaced here; its last state is preserved in the
uncommitted diff history. Manual-task core infrastructure
(``core.task_manager``, ``bin/devhub-task``, notifications, caches and
data) is untouched and keeps working headlessly.
"""

from __future__ import annotations

from core.opencode_cache import OpencodeCache
from ui.opencode_tab import OpencodeTab, TodoWorker, UsageWorker

__all__ = ["TasksTab", "OpencodeTab", "TodoWorker", "UsageWorker",
           "OpencodeCache"]


class TasksTab(OpencodeTab):
    """Compatibility name for the OpenCode activity tab.

    The visible navigation entry is "Actividad" (Fase 3). This name is
    kept so existing imports, ``window.tasks_tab``, config alignment
    and test patch targets keep working. No behaviour is added on top
    of :class:`OpencodeTab`.
    """
