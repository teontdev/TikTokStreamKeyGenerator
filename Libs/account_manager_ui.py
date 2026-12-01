"""Dialog to add, rename, remove and pick the accounts known to this app (spec 001, 3.7)."""
import os
import secrets
import shutil

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QFileDialog, QHBoxLayout, QHeaderView, QInputDialog, QLabel,
                               QLineEdit, QTableWidgetItem, QVBoxLayout)

from Libs import net_proxy
from Libs.accounts import AccountLock, AccountStoreError, load_cookie_entries
from Libs.fluent_ui import AccentDialog, AccentMessageBox as QMessageBox, PrimaryPushButton, PushButton, TableWidget, style_controls
from Libs.gui_tasks import BackgroundTask, Work
from Libs.studio_cookies import read_studio_accounts
from Libs.studio_import_ui import StudioImportDialog

COLUMNS = ("Label", "TikTok user", "Cookies", "Background", "Proxy")


class AccountManagerDialog(AccentDialog):
    def __init__(self, store, current_account_id, lock_dir, on_use, parent=None):
        super().__init__(parent)
        self.store, self.current_account_id, self.lock_dir, self.on_use = store, current_account_id, lock_dir, on_use
        self.busy = False
        self.checking = False  # Check IP: separate from busy so a stalled proxy never blocks closing the dialog
        self.cookies_updated = set()  # ids whose cookies were replaced in place
        self.setWindowTitle("Manage accounts")
        self.resize(720, 420)
        self.setMinimumWidth(560)
        layout = QVBoxLayout(self)
        note = QLabel("Each account has its own cookies, device and live settings. "
                      "Accounts marked Running keep their stream in the background.")
        note.setTextFormat(Qt.PlainText)
        note.setWordWrap(True)
        layout.addWidget(note)
        self.table = TableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(list(COLUMNS))
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        for column in range(len(COLUMNS)):
            mode = QHeaderView.Stretch if column < 2 else QHeaderView.ResizeToContents
            self.table.horizontalHeader().setSectionResizeMode(column, mode)
        layout.addWidget(self.table, 1)
        self.status_label = QLabel()
        self.status_label.setTextFormat(Qt.PlainText)
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        buttons = QHBoxLayout()
        self.add_file_button = PushButton("Add from cookies file…")
        self.add_studio_button = PushButton("Add from LIVE Studio…")
        self.add_empty_button = PushButton("Add empty account")
        self.rename_button = PushButton("Rename")
        self.proxy_button = PushButton("Proxy…")
        self.check_ip_button = PushButton("Check IP")
        self.remove_button = PushButton("Remove")
        self.use_button = PrimaryPushButton("Use this account")
        close_button = PushButton("Close")
        # Two rows: nine buttons on one row get their labels clipped at the default width.
        add_row = QHBoxLayout()
        for button in (self.add_file_button, self.add_studio_button, self.add_empty_button):
            add_row.addWidget(button)
        add_row.addStretch(1)
        layout.addLayout(add_row)
        for button in (self.rename_button, self.proxy_button, self.check_ip_button, self.remove_button):
            buttons.addWidget(button)
        buttons.addStretch(1)
        buttons.addWidget(self.use_button)
        buttons.addWidget(close_button)
        layout.addLayout(buttons)
        self.add_file_button.clicked.connect(self.add_from_file)
        self.add_studio_button.clicked.connect(self.add_from_studio)
        self.add_empty_button.clicked.connect(self.add_empty)
        self.rename_button.clicked.connect(self.rename)
        self.proxy_button.clicked.connect(self.set_proxy)
        self.check_ip_button.clicked.connect(self.check_ip)
        self.remove_button.clicked.connect(self.remove)
        self.use_button.clicked.connect(self.use)
        close_button.clicked.connect(self.reject)
        self.table.itemSelectionChanged.connect(self.update_buttons)
        if os.name != "nt":
            self.add_studio_button.hide()
        self.refresh(select=current_account_id)
        style_controls(self)
        self.resize(max(self.width(), self.sizeHint().width()), self.height())  # large fonts/DPI: never clip button labels

    # -- table ----------------------------------------------------------
    def cookies_status(self, account):
        path = self.store.cookies_path(account)
        if not os.path.isfile(path):
            return "Missing"
        try:
            load_cookie_entries(path)
        except Exception:
            return "Invalid"
        return "OK"

    def is_running(self, account_id):
        return AccountLock.is_locked_elsewhere(self.lock_dir, account_id)

    def refresh(self, select=None):
        accounts = self.store.load()
        self._rows = [a["id"] for a in accounts]
        self.table.setRowCount(len(accounts))
        for row, account in enumerate(accounts):
            label = account.get("label", "")
            if account["id"] == self.current_account_id:
                label += "  (selected)"
            values = (label, "@" + account["username"] if account.get("username") else "",
                      self.cookies_status(account), "Running" if self.is_running(account["id"]) else "",
                      net_proxy.mask(account.get("net_proxy", "")))
            for column, text in enumerate(values):
                self.table.setItem(row, column, QTableWidgetItem(text))
        if select in self._rows:
            self.table.selectRow(self._rows.index(select))
        self.update_buttons()

    def selected_id(self):
        row = self.table.currentRow()
        return self._rows[row] if 0 <= row < len(self._rows) else None

    def update_buttons(self):
        selected, enabled = self.selected_id(), not self.busy
        for button in (self.rename_button, self.remove_button, self.use_button):
            button.setEnabled(selected is not None and enabled)
        self.check_ip_button.setEnabled(selected is not None and enabled and not self.checking)
        self.proxy_button.setEnabled(selected is not None and enabled and not self.is_running(selected))
        for button in (self.add_file_button, self.add_studio_button, self.add_empty_button):
            button.setEnabled(enabled)

    def reject(self):
        if not self.busy:  # a LIVE Studio read is still running; its result would open a dialog later
            super().reject()

    def say(self, text):
        self.status_label.setText(text)

    # -- actions --------------------------------------------------------
    def add_from_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Select Cookies JSON", "", "JSON files (*.json);;All files (*.*)")
        if not path:
            return
        try:
            account = self.store.create(cookies_source=path)
        except (RuntimeError, OSError, ValueError) as exc:
            QMessageBox.critical(self, "Cannot add account", f"Invalid cookies JSON: {exc}")
            return
        self.say(f"Added {account['label']}.")
        self.refresh(select=account["id"])

    def add_empty(self):
        try:
            account = self.store.create()
        except (AccountStoreError, OSError) as exc:
            QMessageBox.critical(self, "Cannot add account", str(exc))
            return
        self.say(f"Added {account['label']}. Log in or import cookies after switching to it.")
        self.refresh(select=account["id"])

    def rename(self):
        account_id = self.selected_id()
        account = self.store.get(account_id) if account_id else None
        if account is None:
            return
        label, accepted = QInputDialog.getText(self, "Rename account", "Label:", text=account.get("label", ""))
        label = label.strip()
        if not accepted or not label:
            return
        try:
            self.store.update(account_id, label=label)
        except (AccountStoreError, OSError) as exc:
            QMessageBox.critical(self, "Cannot rename account", str(exc))
            return
        self.refresh(select=account_id)

    def set_proxy(self):
        account_id = self.selected_id()
        account = self.store.get(account_id) if account_id else None
        if account is None or self.is_running(account_id):
            return
        old = account.get("net_proxy", "") or ""
        # Password echo: the stored value includes the proxy password (screen sharing / over-the-shoulder).
        text, accepted = QInputDialog.getText(self, "Account proxy", "Proxy (ip:port:user:pass, để trống = không dùng):",
                                              echo=QLineEdit.EchoMode.Password, text=old)
        if not accepted or self.is_running(account_id):  # D7: the agent may have started while the dialog was open
            return
        try:
            parsed = net_proxy.parse(text)
        except ValueError as exc:
            QMessageBox.critical(self, "Cannot set proxy", str(exc))
            return
        if old and not parsed and QMessageBox.question(
                self, "Remove proxy",
                f"Remove the proxy of {account.get('label', account_id)}?\n\n"
                "TikTok traffic of this account will then go directly from this computer's IP.",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        if self.is_running(account_id):  # D7 again: the agent may have started while the confirmation was open
            return
        try:
            self.store.update(account_id, net_proxy=parsed)
        except (AccountStoreError, OSError):
            QMessageBox.critical(self, "Cannot set proxy", "Cannot save the proxy.")
            return
        self.refresh(select=account_id)

    def check_ip(self):
        account_id = self.selected_id()
        account = self.store.get(account_id) if account_id else None
        if account is None or self.busy or self.checking:
            return
        label, proxy = account.get("label", account_id), account.get("net_proxy", "") or ""
        shown = net_proxy.mask(proxy)

        def done(ip):
            self._finish_check(f"{label}: exit IP {ip} via proxy {shown}" if shown else f"{label}: exit IP {ip} (no proxy, direct)")

        self.checking = True
        self.update_buttons()
        self.say(f"{label}: checking exit IP…")
        BackgroundTask(self, Work(net_proxy.check_exit_ip, proxy), done,
                       lambda error: self._finish_check(f"{label}: IP check failed: {error}")).start()

    def _finish_check(self, text):
        self.checking = False
        self.update_buttons()
        self.say(text)

    def remove(self):
        account_id = self.selected_id()
        account = self.store.get(account_id) if account_id else None
        if account is None:
            return
        label = account.get("label", account_id)
        if account_id == self.current_account_id:
            QMessageBox.warning(self, "Cannot remove", f"{label} is the selected account. Switch to another account first.")
            return
        if self.is_running(account_id):
            QMessageBox.warning(self, "Cannot remove", f"{label} is streaming in the background. End the live first.")
            return
        if QMessageBox.question(
                self, "Remove account",
                f"Remove {label}?\n\nIts folder is moved to accounts/_removed and can be restored by hand.",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        try:
            self.store.remove(account_id)
        except (AccountStoreError, OSError) as exc:
            QMessageBox.critical(self, "Cannot remove account", str(exc))
            return
        self.say(f"Removed {label}.")
        self.refresh(select=self.current_account_id)

    def use(self):
        account_id = self.selected_id()
        if account_id is None:
            return
        if account_id == self.current_account_id or self.on_use(account_id):
            self.current_account_id = account_id
            self.accept()
        else:
            QMessageBox.information(self, "Cannot switch now", "Finish the current operation, then try again.")

    # -- LIVE Studio ----------------------------------------------------
    def add_from_studio(self):
        if self.busy:
            return
        self.busy = True
        self.update_buttons()
        self.say("Reading LIVE Studio accounts…")
        BackgroundTask(self, Work(read_studio_accounts), self._on_studio_accounts, self._on_studio_failed).start()

    def _on_studio_failed(self, error):
        self.busy = False
        self.update_buttons()
        self.say("")
        QMessageBox.critical(self, "LIVE Studio", str(error))

    def _on_studio_accounts(self, studio_accounts):
        self.busy = False
        self.update_buttons()
        self.say("")
        staging = os.path.join(self.store.root, "accounts", "_staging", secrets.token_hex(4))
        try:
            os.makedirs(staging, exist_ok=True)
            dialog = StudioImportDialog(studio_accounts, output_dir=staging, parent=self)
            if dialog.exec() == QDialog.Accepted and dialog.saved_path:
                self._store_studio_cookies(dialog.selected_account(), dialog.saved_path)
        except (AccountStoreError, RuntimeError, OSError, ValueError) as exc:
            QMessageBox.critical(self, "Cannot import account", str(exc))
        finally:
            shutil.rmtree(staging, ignore_errors=True)

    def _store_studio_cookies(self, studio_account, saved_path):
        user_id = str(getattr(studio_account, "user_id", "") or "")
        username = str(getattr(studio_account, "username", "") or "")
        existing = next((a for a in self.store.load() if user_id and a.get("user_id") == user_id), None)
        if existing is None:
            account = self.store.create(label=("@" + username) if username else "", username=username,
                                        user_id=user_id, cookies_source=saved_path)
            self.say(f"Added {account['label']}.")
            self.refresh(select=account["id"])
            return
        if self.is_running(existing["id"]):  # the agent reads these cookies while it streams
            self.say(f"{existing.get('label', 'The account')} is streaming in the background; end the live first.")
            return
        destination = os.path.join(self.store.account_dir(existing["id"]), "cookies.json")
        os.makedirs(os.path.dirname(destination), exist_ok=True)
        shutil.copy2(saved_path, destination)
        self.store.update(existing["id"], cookies_path=self.store.relative_cookies_path(destination))
        self.cookies_updated.add(existing["id"])
        self.say(f"{existing.get('label', 'The account')} was already registered; its cookies were updated.")
        self.refresh(select=existing["id"])
