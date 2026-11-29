"""Virtual copies: extra frames of one scan, each with its own edit and mark (``#copy:<n>``)."""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from negpy.desktop.controller import AppController
from negpy.desktop.session import DesktopSessionManager
from negpy.domain.models import ExportConfig, WorkspaceConfig
from negpy.infrastructure.storage.repository import StorageRepository
from negpy.services.assets import rolls, virtual_copies
from negpy.services.assets.sidecar import load_or_promote, write_sidecar
from negpy.services.export.templating import render_export_filename


def _cfg(density: float) -> WorkspaceConfig:
    c = WorkspaceConfig()
    return replace(c, exposure=replace(c.exposure, density=density))


@pytest.fixture
def repo(tmp_path):
    r = StorageRepository(str(tmp_path / "edits.db"), str(tmp_path / "settings.db"))
    r.initialize()
    return r


def test_a_copy_hash_names_its_source_and_number():
    h = virtual_copies.copy_hash("ha#1", 2)
    assert h == "ha#1#copy:2"
    assert virtual_copies.copy_number(h) == 2
    assert virtual_copies.copy_number(rolls.roll_edit_hash(h, "r1")) == 2
    assert virtual_copies.source_hash(rolls.roll_edit_hash(h, "r1")) == "ha#1"
    assert rolls.unforked_hash(rolls.roll_edit_hash(h, "r1")) == h
    assert virtual_copies.copy_number("ha#1") == 0


def test_numbers_grow_and_a_removed_copy_frees_only_its_own(repo):
    assert virtual_copies.add_copy(repo, "ha") == 1
    assert virtual_copies.add_copy(repo, "ha") == 2
    virtual_copies.remove_copy(repo, "ha", 1)
    assert virtual_copies.copies_of(repo, "ha") == [2]
    assert virtual_copies.add_copy(repo, "ha") == 3
    virtual_copies.remove_copy(repo, "ha", 2)
    virtual_copies.remove_copy(repo, "ha", 3)
    assert virtual_copies.copies_of(repo, "ha") == []


def test_discovery_places_each_copy_after_its_source_with_clear_marks(repo):
    virtual_copies.add_copy(repo, "ha")
    assets = [
        {"name": "a.tif", "path": "/p/a.tif", "hash": "ha", "keeper": True},
        {"name": "b.tif", "path": "/p/b.tif", "hash": "hb"},
    ]
    out = virtual_copies.with_copies(repo, assets)
    assert [a["hash"] for a in out] == ["ha", "ha#copy:1", "hb"]
    copy = out[1]
    assert copy["copy"] == 1 and copy["path"] == "/p/a.tif"
    assert copy["name"] == "a.tif (Copy 1)"
    assert not copy["keeper"]


def test_a_copy_of_a_copy_is_named_after_the_scan():
    first = virtual_copies.make_copy_asset({"name": "a.tif", "path": "/p/a.tif", "hash": "ha"}, "ha", 1)
    second = virtual_copies.make_copy_asset(first, "ha", 2)
    assert second["name"] == "a.tif (Copy 2)"


def test_a_copy_skips_the_sidecar_and_path_fallback_of_its_source(repo, tmp_path):
    path = str(tmp_path / "a.tif")
    open(path, "w").close()
    repo.save_file_settings("ha", _cfg(1.2), file_path=path)
    write_sidecar(path, _cfg(1.2))
    assert load_or_promote(repo, "ha#copy:1", path, forked=True) is None


def test_an_export_of_a_copy_takes_its_number():
    settings = ExportConfig(filename_pattern="{{ original_name }}")
    assert render_export_filename("/p/a.tif", settings, copy=2) == "a-Copy2"
    assert render_export_filename("/p/a.tif", settings) == "a"


def _controller(repo):
    session = DesktopSessionManager(repo)
    session.state.uploaded_files = [
        {"name": "a.tif", "path": "/p/a.tif", "hash": "ha"},
        {"name": "b.tif", "path": "/p/b.tif", "hash": "hb"},
    ]
    session.state.selected_file_idx = 0
    session.state.selected_indices = [0]
    session.state.current_file_hash = "ha"
    session.state.current_file_path = "/p/a.tif"
    session.state.config = _cfg(1.4)
    session.select_file = MagicMock()
    session.remove_files = MagicMock(side_effect=lambda idx: [session.state.uploaded_files.pop(i) for i in sorted(idx, reverse=True)])
    session.end_frame_previews = MagicMock()
    ctrl = AppController.__new__(AppController)
    ctrl.session = session
    ctrl.state = session.state
    ctrl.set_status = MagicMock()
    return ctrl


def test_a_new_copy_starts_from_the_live_edit_and_opens(repo):
    ctrl = _controller(repo)
    AppController.request_virtual_copy(ctrl)
    files = ctrl.state.uploaded_files
    assert files[-1]["hash"] == "ha#copy:1"
    saved = repo.load_file_settings("ha#copy:1")
    assert saved is not None and saved.exposure.density == pytest.approx(1.4)
    ctrl.session.select_file.assert_called_once_with(len(files) - 1)


def test_a_copy_of_a_roll_fork_belongs_to_the_scan(repo):
    ctrl = _controller(repo)
    ctrl.state.uploaded_files[0]["hash"] = "ha#roll:r1"
    ctrl.state.current_file_hash = "ha#roll:r1"
    AppController.request_virtual_copy(ctrl)
    assert virtual_copies.copies_of(repo, "ha") == [1]
    assert ctrl.state.uploaded_files[-1]["hash"] == "ha#copy:1"


def test_a_stitch_takes_no_copy(repo):
    ctrl = _controller(repo)
    ctrl.state.uploaded_files[0]["stitch_paths"] = ("/p/a.tif", "/p/c.tif")
    AppController.request_virtual_copy(ctrl)
    assert len(ctrl.state.uploaded_files) == 2
    assert ctrl.set_status.call_args.kwargs["kind"] == "warning"


def test_removing_a_copy_deletes_its_edit_and_mark_and_keeps_the_source(repo):
    ctrl = _controller(repo)
    AppController.request_virtual_copy(ctrl)
    repo.save_file_settings("ha", _cfg(1.1), file_path="/p/a.tif")
    repo.save_file_mark("ha#copy:1", "keeper")
    AppController.request_remove_virtual_copies(ctrl, [2])
    assert [f["hash"] for f in ctrl.state.uploaded_files] == ["ha", "hb"]
    assert repo.load_file_settings("ha#copy:1") is None
    assert "ha#copy:1" not in repo.load_file_marks()
    assert repo.load_file_settings("ha") is not None
    assert virtual_copies.copies_of(repo, "ha") == []


def test_trashing_a_file_unloads_its_copies(tmp_path, monkeypatch):
    path = str(tmp_path / "a.tif")
    open(path, "w").close()
    monkeypatch.setattr("negpy.desktop.controller.move_to_trash", lambda p: "")
    ctrl = MagicMock()
    ctrl.state.uploaded_files = [
        {"path": path, "hash": "ha"},
        {"path": "/p/b.tif", "hash": "hb"},
        {"path": path, "hash": "ha#copy:1", "copy": 1},
    ]
    AppController.move_frames_to_trash(ctrl, [0])
    ctrl.session.remove_files.assert_called_once_with([0, 2])


def test_the_trash_on_only_copies_removes_them(monkeypatch):
    from negpy.desktop.view import file_actions

    monkeypatch.setattr(file_actions, "confirm_remove_virtual_copies", lambda parent, n: n == 1)
    state = SimpleNamespace(
        uploaded_files=[{"path": "a"}, {"path": "a", "hash": "ha#copy:1", "copy": 1}], selected_indices=[1], selected_file_idx=1
    )
    ctrl = MagicMock(session=SimpleNamespace(state=state))
    file_actions.move_selected_to_trash(None, ctrl)
    ctrl.request_remove_virtual_copies.assert_called_once_with([1])
    ctrl.move_frames_to_trash.assert_not_called()


def test_a_selection_that_mixes_copies_and_files_does_not_go_to_the_trash(monkeypatch):
    from negpy.desktop.view import file_actions

    warned = []
    monkeypatch.setattr(file_actions, "warn_trash_virtual_copy", lambda parent: warned.append(True))
    state = SimpleNamespace(
        uploaded_files=[{"path": "a"}, {"path": "a", "hash": "ha#copy:1", "copy": 1}], selected_indices=[0, 1], selected_file_idx=0
    )
    ctrl = MagicMock(session=SimpleNamespace(state=state))
    file_actions.move_selected_to_trash(None, ctrl)
    assert warned
    ctrl.move_frames_to_trash.assert_not_called()


def test_a_resplit_remaps_a_copy_of_a_half(repo):
    from negpy.domain.models import RetouchConfig
    from negpy.services.assets.half_frame import HalfGeometry, remap_point

    number = virtual_copies.add_copy(repo, "H#1")
    copy = virtual_copies.copy_hash("H#1", number)
    repo.save_file_settings(copy, WorkspaceConfig(retouch=RetouchConfig(manual_dust_spots=[(0.4, 0.4, 6)])), file_path="/p/a.tif")
    ctrl = MagicMock()
    ctrl.session.repo = repo
    ctrl._path_for_base_hash.return_value = "/p/a.tif"
    old, new = HalfGeometry(split_x=0.5), HalfGeometry(split_x=0.6)

    AppController._remap_half_frame_edits(ctrl, "H", new, old)

    x, y, _ = repo.load_file_settings(copy).retouch.manual_dust_spots[0]
    assert (x, y) == pytest.approx(remap_point(0.4, 0.4, 1, old, new))
