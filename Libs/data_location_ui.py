"""Settings page "Data" and the start-up check for the data folder (spec 001, 3.9).

The data folder (config.json, accounts/...) can live on OneDrive. Changing it copies the data, writes the
pointer file and restarts the panel; logs and locks always stay next to the app.
"""
import os
import shutil
import sys

from PySide6.QtCore import QProcess, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QLabel

from Libs import app_paths
from Libs.accounts import AccountStore, AccountStoreError, copy_data_dir
from Libs.fluent_ui import AccentMessageBox as QMessageBox, CaptionLabel, PushButton, section

RETRY, CHOOSE, DEFAULT, EXIT = "retry", "choose", "default", "exit"


def relaunch_command(account_id):
    """Program and arguments that start a fresh panel on ``account_id`` (same way AgentHub starts agents)."""
    script = os.path.abspath(sys.argv[0]) if sys.argv and sys.argv[0] else ""
    args = ["--account", account_id] if account_id else []
    if app_paths.is_frozen_build():
        return (script if os.path.exists(script) else sys.executable), args
    pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    return (pythonw if os.path.exists(pythonw) else sys.executable), [script, *args]


def start_new_panel(account_id):
    program, args = relaunch_command(account_id)
    return QProcess.startDetached(program, args)


class DataLocationPage:
    """The Data page; ``window`` provides the agent hub, ``save_config``, ``restart_panel`` and ``show_error``."""

    def __init__(self, window):
        self.window = window
        self.panel, layout = section("Data")
        note = CaptionLabel("Settings, accounts and cookies are stored in this folder. Put it on OneDrive to keep "
                            "them across machines (never run the same account on two machines at once).")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.path_label = QLabel()
        self.path_label.setWordWrap(True)
        self.path_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.path_label)
        row = QHBoxLayout()
        self.change_button = PushButton("Change…")
        self.open_button = PushButton("Open folder")
        self.reset_button = PushButton("Reset to default")
        for button in (self.change_button, self.open_button, self.reset_button):
            row.addWidget(button)
        row.addStretch(1)
        layout.addLayout(row)
        self.logs_label = CaptionLabel()
        self.logs_label.setWordWrap(True)
        layout.addWidget(self.logs_label)
        layout.addStretch(1)
        self.change_button.clicked.connect(self.change)
        self.open_button.clicked.connect(self.open_folder)
        self.reset_button.clicked.connect(self.reset)
        self.refresh()

    def refresh(self):
        self.path_label.setText(app_paths.user_data_dir())
        self.logs_label.setText(f"Logs always stay on this computer: {app_paths.logs_dir()}")
        self.reset_button.setEnabled(app_paths.configured_data_dir() is not None)

    def open_folder(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(app_paths.user_data_dir()))

    def change(self):
        folder = QFileDialog.getExistingDirectory(self.window.settings_dialog, "Choose the data folder",
                                                  app_paths.user_data_dir())
        if folder:
            self.switch_to(folder)

    def reset(self):
        if app_paths.configured_data_dir() is None:
            return
        self.switch_to(app_paths.app_home_dir(), reset=True)

    def switch_to(self, target, reset=False):
        """Steps 1-5 of spec 3.9. Returns True when the panel is restarting on the new folder."""
        window = self.window
        if window.agent_hub.any_running():
            window.show_error("Stop all background streams first.")
            return False
        current, target = os.path.abspath(app_paths.user_data_dir()), os.path.abspath(target)
        if os.path.normcase(current) == os.path.normcase(target):
            return False
        present = [name for name in ("config.json", "accounts.json", "campaign_views.json")
                   if os.path.exists(os.path.join(target, name))]
        accounts = os.path.join(target, "accounts")
        if os.path.isdir(accounts) and os.listdir(accounts):
            present.append("accounts/")
        if present:
            answer = QMessageBox.question(
                window.settings_dialog, "Use existing data?",
                f"{target} already contains {' and '.join(present)}.\n\nUse the data in that folder? "
                "It may be older than the data in the current folder. Nothing is overwritten or deleted.",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if answer != QMessageBox.Yes:
                return False
            try:
                AccountStore(target).load()
            except AccountStoreError as exc:
                window.show_error(f"The data in {target} cannot be used: {exc}\nNothing was changed.")
                return False
        else:
            window.save_config(show_message=False)  # so the copy carries the latest settings
            try:
                copy_data_dir(current, target)
            except (AccountStoreError, OSError, shutil.Error) as exc:
                window.show_error(f"Could not copy the data to {target}: {exc}\nNothing was changed.")
                return False
        try:
            app_paths.set_configured_data_dir(None if reset else target)
        except OSError as exc:
            window.show_error(f"Could not save the new data folder: {exc}")
            return False
        window.restart_panel(window.account_id)
        return True


def _ask_startup_choice(path):
    box = QMessageBox(QMessageBox.Warning, "Data folder unavailable",
                      f"The data folder is not available:\n{path}\n\nIf it is on OneDrive, wait for it to mount and "
                      "retry. Your accounts are not lost.")
    buttons = {box.addButton("Retry", QMessageBox.AcceptRole): RETRY,
               box.addButton("Choose another folder…", QMessageBox.ActionRole): CHOOSE,
               box.addButton("Use default folder", QMessageBox.ActionRole): DEFAULT,
               box.addButton("Exit", QMessageBox.RejectRole): EXIT}
    box.exec()
    return buttons.get(box.clickedButton(), EXIT)


def ensure_data_dir_available():
    """Loop until the data folder exists or the user exits. Returns False for Exit."""
    while True:
        ok, path = app_paths.data_dir_available()
        if ok:
            return True
        choice = _ask_startup_choice(path)
        if choice == EXIT:
            return False
        try:
            if choice == CHOOSE:
                folder = QFileDialog.getExistingDirectory(None, "Choose the data folder", os.path.expanduser("~"))
                if folder:
                    app_paths.set_configured_data_dir(folder)
            elif choice == DEFAULT:
                app_paths.set_configured_data_dir(None)
        except OSError as exc:
            QMessageBox.critical(None, "Data folder", f"Could not save the data folder setting: {exc}")
