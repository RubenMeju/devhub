"""Suite dedicada de ``MusicQueueState`` (F4).

Hasta F4 los invariantes de la cola (``remove_at`` con desacoplada,
``reorder`` remapeando el historial, poda de la caché de existencia,
``walk`` con repeat) solo se probaban de forma incidental vía
``OcioTab``. Aquí se fijan directamente sobre la clase pura (sin Qt).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from ui.music_queue_state import MusicQueueState


def _tracks(tmp_path: Path, names=("a.mp3", "b.mp3", "c.mp3", "d.mp3")):
    out = []
    for name in names:
        path = tmp_path / name
        path.write_bytes(b"x")
        out.append({"path": str(path), "title": name, "kind": "music"})
    return out


@pytest.fixture()
def tracks(tmp_path):
    return _tracks(tmp_path)


@pytest.fixture()
def state(tracks):
    st = MusicQueueState()
    st.start(tracks)
    return st


def _paths(rows):
    return [Path(r["path"]).name for r in rows]


# ------------------------------------------------------------------
# start / go_to / deactivate / take_detached
# ------------------------------------------------------------------

def test_start_resets_everything(state, tracks):
    state.shuffle_order = [3, 2, 1, 0]
    state.detached_pos = 2
    state.play_history = [0, 1, 2, 3]
    target = state.start(tracks, 1)
    assert target["path"] == tracks[1]["path"]
    assert _paths(state.queue) == ["a.mp3", "b.mp3", "c.mp3", "d.mp3"]
    assert state.pos == 1
    assert state.active is True
    assert state.shuffle_order is None
    assert state.detached_pos is None
    assert state.play_history == [1]


def test_start_empty_keeps_previous(state):
    assert state.start([]) is None
    assert len(state.queue) == 4
    assert state.pos == 0


def test_start_clamps_pos(tracks):
    st = MusicQueueState()
    st.start(tracks, 99)
    assert st.pos == 3
    st.start(tracks, -5)
    assert st.pos == 0


def test_go_to_notes_history_by_default(state):
    assert state.go_to(2) is True
    assert state.pos == 2
    assert state.play_history == [0, 2]
    assert state.go_to(1, note=False) is True
    assert state.play_history == [0, 2]  # sin anotar


def test_go_to_activate_and_clear_detached(state):
    state.deactivate()
    state.detached_pos = 3
    assert state.go_to(1, activate=True, clear_detached=True) is True
    assert state.active is True
    assert state.detached_pos is None


def test_go_to_rejects_invalid(state):
    for bad in (99, -1, None, "x"):
        assert state.go_to(bad) is False
    assert state.pos == 0


def test_deactivate_and_take_detached(state):
    state.detached_pos = 2
    assert state.take_detached() == 2
    assert state.take_detached() is None
    state.deactivate()
    assert state.active is False
    assert state.pos == -1


# ------------------------------------------------------------------
# remove_at / reorder / clear
# ------------------------------------------------------------------

def test_remove_before_pos_shifts_and_remaps_history(state):
    state.go_to(1)
    state.go_to(2)
    assert state.play_history == [0, 1, 2]
    assert state.remove_at(0) is True
    assert _paths(state.queue) == ["b.mp3", "c.mp3", "d.mp3"]
    assert state.pos == 1
    assert state.play_history == [0, 1]
    assert state.shuffle_order is None


def test_remove_current_marks_detached(state):
    state.go_to(1)  # suena b
    assert state.remove_at(1) is True
    assert _paths(state.queue) == ["a.mp3", "c.mp3", "d.mp3"]
    assert state.detached_pos == 1  # la sucesora (c) ocupa el hueco
    assert state.pos == 1
    assert state.active is True


def test_remove_detached_successor_follows(state):
    state.go_to(1)
    state.remove_at(1)  # fuera b (desacoplada): sucesora c en 1
    assert state.remove_at(1) is True  # fuera c: sucesora d en 1
    assert _paths(state.queue) == ["a.mp3", "d.mp3"]
    assert state.detached_pos == 1


def test_remove_last_current_detaches_none(state):
    state.go_to(3)
    assert state.remove_at(3) is True
    assert state.pos == 2
    assert state.detached_pos is None


def test_remove_at_invalid(state):
    assert state.remove_at(99) is False
    assert state.remove_at(-1) is False
    assert len(state.queue) == 4
    empty = MusicQueueState()
    assert empty.remove_at(0) is False


def test_reorder_follows_current_and_remaps_history(state):
    state.go_to(1)
    state.go_to(2)  # historial [0, 1, 2], suena c (índice 2)
    state.shuffle_order = [0, 1, 2, 3]
    state.detached_pos = 1
    assert state.reorder([2, 0, 1, 3]) is True
    assert _paths(state.queue) == ["c.mp3", "a.mp3", "b.mp3", "d.mp3"]
    assert state.pos == 0  # la pista actual se sigue por identidad
    assert state.play_history == [1, 2, 0]
    assert state.shuffle_order is None
    assert state.detached_pos is None


def test_reorder_rejects_bad_permutations(state):
    before = _paths(state.queue)
    for bad in ([0, 1], [0, 0, 1, 2], [0, 1, 2, 9], None, "abc"):
        assert state.reorder(bad) is False
    assert _paths(state.queue) == before


def test_clear_keeps_only_current(state):
    state.go_to(2)
    state.clear()
    assert _paths(state.queue) == ["c.mp3"]
    assert state.pos == 0
    assert state.active is True
    assert state.play_history == [0]


def test_clear_without_current_empties():
    st = MusicQueueState()
    st.clear()
    assert st.queue == []
    assert st.pos == -1
    assert st.active is False


# ------------------------------------------------------------------
# walk / has_nav / historial «anterior»
# ------------------------------------------------------------------

def test_walk_skips_missing_files(tmp_path):
    tracks = _tracks(tmp_path)
    Path(tracks[1]["path"]).unlink()  # b desaparece antes de arrancar
    st = MusicQueueState()
    st.start(tracks)
    assert st.walk(1, 0, shuffle_enabled=False, repeat_mode="off") == 2
    assert st.walk(-1, 2, shuffle_enabled=False, repeat_mode="off") == 0


def test_walk_repeat_all_wraps(state):
    assert state.walk(1, 3, shuffle_enabled=False, repeat_mode="off") is None
    assert state.walk(1, 3, shuffle_enabled=False, repeat_mode="all") == 0
    assert state.walk(-1, 0, shuffle_enabled=False, repeat_mode="all") == 3


def test_walk_inactive_or_empty(state):
    state.deactivate()
    assert state.walk(1, None, shuffle_enabled=False, repeat_mode="all") is None
    empty = MusicQueueState()
    assert empty.walk(1, None, shuffle_enabled=False, repeat_mode="all") is None


def test_has_nav(state):
    assert state.has_nav(shuffle_enabled=False, repeat_mode="off") == (True, False)
    state.go_to(3)
    assert state.has_nav(shuffle_enabled=False, repeat_mode="off") == (False, True)
    assert state.has_nav(shuffle_enabled=False, repeat_mode="all") == (True, True)
    state.deactivate()
    assert state.has_nav(shuffle_enabled=False, repeat_mode="all") == (False, False)


def test_effective_order_shuffle_puts_current_first(state):
    state.go_to(2)
    order = state.effective_order(True)
    assert sorted(order) == [0, 1, 2, 3]
    assert order[0] == 2
    # Sin shuffle: secuencial, sin tocar la permutación guardada.
    assert state.effective_order(False) == [0, 1, 2, 3]


def test_prev_from_history_consumes_stack(state):
    state.go_to(1)
    state.go_to(2)
    assert state.prev_from_history() == 1
    state.go_to(1, note=False)
    assert state.prev_from_history() == 0
    state.go_to(0, note=False)
    assert state.prev_from_history() is None


def test_prev_from_history_requires_top_is_current(state):
    state.go_to(1)  # historial [0, 1]
    state.pos = 0  # cima (1) != posición (0): sin historial utilizable
    assert state.prev_from_history() is None


def test_note_played_dedupes_and_caps(state):
    state.note_played(1)
    state.note_played(1)
    assert state.play_history == [0, 1]
    for i in range(250):
        state.note_played(i % 4)
    assert len(state.play_history) == 200


def test_reset_history(state):
    state.go_to(2)
    state.reset_history()
    assert state.play_history == []


# ------------------------------------------------------------------
# Caché de existencia (TTL + poda)
# ------------------------------------------------------------------

def test_path_exists_and_track_exists(state, tracks):
    assert state.path_exists(tracks[0]["path"]) is True
    assert state.path_exists("") is False
    assert state.path_exists("/no/existe.mp3") is False
    assert state.track_exists(tracks[1]) is True
    assert state.track_exists({"path": "/no.mp3"}) is False
    assert state.track_exists(None) is False


def test_path_exists_prunes_stale_over_cap(state, tmp_path):
    real = tmp_path / "real.mp3"
    real.write_bytes(b"x")
    state.exists_cache = {f"/nope{i}.mp3": (0.0, False) for i in range(8192)}
    assert state.path_exists(str(real)) is True
    # La inserción superó el tope: las entradas viejas se podaron.
    assert len(state.exists_cache) <= 2
    assert str(real) in state.exists_cache
