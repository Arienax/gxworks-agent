# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Native import guards and outcome detection, using no desktop access."""
from types import SimpleNamespace

import pytest

from gxworks2 import project_import, ui_automation
from gxworks2.project_import import GXWProjectAutomation, import_gxw_project


class Window:
    def __init__(self):
        self.title = "GX Works2 - old project"
        self.keys = []

    def set_focus(self):
        pass

    def type_keys(self, keys):
        self.keys.append(keys)

    def window_text(self):
        return self.title

    def is_enabled(self):
        return True


def automation(*, existing_dialog=None, picker="打开工程", after_dialog=None):
    window = Window()
    events = []

    def wait_for_picker(_, title_pattern):
        assert title_pattern.fullmatch(picker)
        return SimpleNamespace(window_text=lambda: picker)

    def submit(dialog, path, *, post_submit):
        assert post_submit and dialog.window_text() == picker
        events.append(path)
        window.title = "GX Works2 ..." + path.name

    ui = SimpleNamespace(
        _native_dialog_handles=lambda _: [7] if existing_dialog or events and after_dialog else [],
        _native_window_title=lambda _: existing_dialog or after_dialog,
        _main_window=lambda _: window,
        _wait_legacy_dialog=wait_for_picker,
        _set_legacy_file_name=submit,
        _native_dialog_text=lambda _: after_dialog,
    )
    driver = GXWProjectAutomation.__new__(GXWProjectAutomation)
    driver.ui, driver.timeout = ui, 0.2
    return driver, window, events


def test_import_never_types_into_an_existing_dialog(tmp_path):
    driver, window, events = automation(existing_dialog="保存工程")
    result = driver.open_project(object(), tmp_path / "gxw_run.gxw")
    assert result["error_code"] == "gx_modal_open" and not result["success"]
    assert window.keys == events == []


@pytest.mark.parametrize("stage,title", [
    ("existing_dialog", "用戶認證"),
    ("picker", "User Authentication"),
    ("after_dialog", "用户认证"),
    ("after_dialog", "使用者驗證"),
])
def test_import_returns_immediately_on_authentication_dialog(monkeypatch, tmp_path, stage, title):
    driver, window, events = automation(**{stage: title})
    monkeypatch.setattr(project_import, "time", SimpleNamespace(
        monotonic=lambda: 0,
        sleep=lambda _: pytest.fail("Authentication should stop the wait immediately"),
    ))
    driver.ui._native_dialog_text = lambda _: pytest.fail("Only the authentication caption should be read")
    path = tmp_path / "gxw_run.gxw"
    result = driver.open_project(object(), path)
    assert not result["success"] and result["error_code"] == "gx_auth_required"
    assert window.keys == ([] if stage == "existing_dialog" else ["^o"])
    assert events == ([path] if stage == "after_dialog" else [])


@pytest.mark.parametrize("button_handle,expected", [
    (22, (22, 0x00F5, 0, 0)),
    (None, (21, 0x0111, 1, 0)),
])
def test_legacy_file_dialog_posts_open_without_waiting_for_modal(monkeypatch, tmp_path, button_handle, expected):
    events = []
    user32 = SimpleNamespace(
        PostMessageW=lambda *args: events.append(args) or True,
        SendMessageW=lambda *_: pytest.fail("Open should not wait for the click handler"),
    )
    monkeypatch.setattr(ui_automation, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(ui_automation.ctypes, "windll", SimpleNamespace(user32=user32), raising=False)
    edit = SimpleNamespace(is_enabled=lambda: True, set_edit_text=events.append)
    button = SimpleNamespace(handle=button_handle, control_id=1, is_enabled=lambda: True)
    controls = {"Edit": [edit], "Button": [button] if button_handle else []}

    def list_controls(class_name):
        return controls[class_name]

    dialog = SimpleNamespace(handle=21, children=list_controls, descendants=list_controls)
    path = tmp_path / "gxw_run.gxw"
    ui_automation.PywinautoGXWorks2UIAutomation._set_legacy_file_name(dialog, path, post_submit=True)
    assert events == [str(path.resolve()), expected]


@pytest.mark.parametrize("message", ["是否保存变更？", "文件名的长度超出了可使用的字符数"])
def test_import_does_not_confirm_save_or_error_dialog(tmp_path, message):
    driver, window, events = automation(after_dialog=message)
    result = driver.open_project(object(), tmp_path / "gxw_run.gxw")
    assert result["error_code"] == "gx_requires_attention"
    assert window.keys == ["^o"] and len(events) == 1


def test_open_success_still_leaves_compile_unverified_and_checks_input_hash(tmp_path):
    driver, window, events = automation()
    path = tmp_path / "gxw_run.gxw"
    path.write_bytes(b"input")
    finder = SimpleNamespace(find_running=lambda: object())
    with pytest.raises(ValueError, match="changed before import"):
        import_gxw_project(path, finder=finder, automation=driver, expected_sha256="wrong")
    assert events == []
    result = import_gxw_project(path, finder=finder, automation=driver)
    assert result["success"] and result["gx_compile_status"] == "unverified"
    assert window.keys == ["^o"] and events == [path]
