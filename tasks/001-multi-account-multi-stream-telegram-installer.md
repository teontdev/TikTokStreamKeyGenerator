# Tasklist 001 — Nhiều account, multi stream chạy ngầm (panel + agent), Telegram, thư mục dữ liệu, bộ cài

Spec: `specs/001-multi-account-multi-stream-telegram-installer.md` (bản 2 — kiến trúc lai panel + agent; đọc spec mục 0, 2, 3 trước khi làm task bất kỳ)

Memory áp dụng: không có. Repo chưa có `AGENTS.md` / `docs/agent-memory/`.

## Quy ước

- **Trạng thái task**: `[ ]` chưa làm · `[*]` đang làm · `[x]` xong.
- **Commit**: mỗi task 1 commit, message `001/T<n>: <mô tả>`. Chỉ stage file của task, cộng file tasklist này.
- **Chạy test**: `.venv\Scripts\python scripts\run_tests.py <module...>` (khả năng lọc module được thêm ở T1). Không lấy full suite làm điều kiện pass nếu baseline (ghi ở T1) đã lỗi sẵn.
- **Secret**: **không bao giờ** stage/commit `_telegram_secret.py` (có sẵn ở root, bị `.gitignore` chặn qua mẫu `/_*.py`). Không in token ra log, terminal hay brief.
- **Đường dẫn dữ liệu**: mọi đường dẫn dữ liệu mới phải tính từ `CONFIG_PATH` **lúc gọi**, vì test patch `gui.CONFIG_PATH`.
- **Phạm vi di chuyển logic**: logic heartbeat/proxy/pause/resume/end được **chuyển nguyên trạng** sang agent, không "cải tiến" (spec mục 4).
- **Người viết** (theo `model-routing`): T1, T2 tự làm được. T3–T12 > 50 dòng → codex/haiku. T7 và T9 lớn nhất: giao codex, không giao haiku.

## Baseline test (điền ở T1)

- Ngày chạy: 2026-11-27 (`.venv` Python 3.11.9, toàn bộ `scripts
un_tests.py`)
- Module fail sẵn trước khi sửa: không có — 20/20 module pass.

---

## [x] T1 — Script chạy app ở root + venv dev + lọc module test + baseline

**Thiết kế:**

- **`run.bat`** (mới, root):
  - `cd /d "%~dp0"`.
  - Chưa có `.venv\Scripts\python.exe`: chạy `py -3.11 -m venv .venv` (lỗi thì `python -m venv .venv`), rồi `.venv\Scripts\python -m pip install -r requirements.txt -r requirements-test.txt`.
  - Tham số `--update`: cài lại requirements, rồi bỏ tham số này khỏi danh sách truyền cho app.
  - Chạy `start "" ".venv\Scripts\pythonw.exe" TiktokStreamKeyGenerator.py <các tham số còn lại>`.
  - Lỗi tạo venv/cài đặt: `echo` thông báo, `pause`, `exit /b 1`.
- **`scripts/run_tests.py`**: nhận danh sách module tuỳ chọn qua `sys.argv[1:]`, chấp nhận cả `test_accounts` lẫn `tests.test_accounts`. Không có tham số thì chạy tất cả như cũ.
- **README**: thêm mục "Run from source on Windows" (`run.bat`, `run.bat --update`).
- **Baseline**: chạy toàn bộ `scripts\run_tests.py` một lần, ghi các module fail vào mục Baseline ở đầu file này.

**Chỉ sửa:** `run.bat` (mới), `scripts/run_tests.py`, `README.md`, file tasklist này.

**Kết quả:** `run.bat` tạo `.venv`, cài requirements, mở app OK (đã đóng); `run_tests.py test_live_settings` chạy đúng 1 module (21 test OK); baseline 20/20 pass.

**Verification:**
- `run.bat` mở được app; đóng app bình thường.
- `.venv\Scripts\python scripts\run_tests.py test_live_settings` chỉ chạy đúng 1 module.
- Mục Baseline đã điền.

---

## [x] T2 — `app_paths`: thư mục dữ liệu cấu hình được, logs cục bộ, ghi JSON atomic

Depends: T1

**Thiết kế** (spec 3.9, 3.3), trong `Libs/app_paths.py`:

- `app_home_dir()`: chuyển nguyên thân hàm `user_data_dir()` hiện tại sang (thư mục exe / macOS Application Support / thư mục source).
- `DATA_LOCATION_FILENAME = "data_location.json"`; `data_location_path()` = `join(app_home_dir(), DATA_LOCATION_FILENAME)`.
- `configured_data_dir() -> str | None`: đọc `{"data_dir": "..."}`. Trả `None` nếu thiếu file, JSON lỗi, không phải dict, giá trị rỗng, hoặc không phải đường dẫn tuyệt đối. Ngược lại trả `os.path.abspath(value)`.
- `user_data_dir()` = `configured_data_dir() or app_home_dir()`. **Không** `makedirs` thư mục được cấu hình.
- `data_dir_available()` → `(os.path.isdir(p), p)`, với `p = user_data_dir()`.
- `set_configured_data_dir(path)`:
  - `path is None`: xoá file con trỏ (không có file thì bỏ qua).
  - Ngược lại: `atomic_write_json(data_location_path(), {"data_dir": abspath(path)})`.
- `logs_dir()`: đổi gốc từ `user_data_dir()` sang `app_home_dir()`, giữ fallback `~/TiktokStreamKeyGenerator-logs`.
- `atomic_write_json(path, data, *, retries=5, delay=0.1)`:
  1. `makedirs(dirname)`.
  2. Ghi `f"{path}.{os.getpid()}.tmp"` (utf-8, `indent=2`).
  3. `os.replace`; gặp `PermissionError` thì thử lại tối đa `retries` lần, `sleep(delay)` giữa các lần.
  4. Hết số lần thử: xoá file tmp rồi raise lỗi cuối cùng.
- Cập nhật docstring module.
- `TiktokStreamKeyGenerator.py`:
  - `:2867` (`_runtime_logs_dir`, nhánh macOS): đổi `user_data_dir()` thành `app_home_dir()`.
  - Cập nhật import ở `:76`.

**Chỉ sửa:** `Libs/app_paths.py`, `TiktokStreamKeyGenerator.py` (chỉ import `:76` và `_runtime_logs_dir`), `tests/test_app_paths.py` (mới).

**Kết quả:** `test_app_paths` (9 test) + `test_client_modes` + `test_release_build` + `test_error_reporting` pass; reviewer Sonnet: APPROVE, finding dọn `.tmp` mọi lỗi đã sửa. Lưu ý cho task sau: `save_config` (`TiktokStreamKeyGenerator.py` ~`:6613`) còn `os.makedirs(dirname(CONFIG_PATH))` có thể tạo thư mục rỗng khi ổ OneDrive chưa mount → T4 chuyển sang `atomic_write_json` và T11 chặn bằng `data_dir_available()`.

**Verification:** `.venv\Scripts\python scripts\run_tests.py test_app_paths test_client_modes test_release_build`

Test mới (patch `app_home_dir` sang thư mục tạm):
- Không có con trỏ → trả thư mục home.
- Con trỏ hợp lệ → trả thư mục trong con trỏ.
- JSON hỏng hoặc đường dẫn tương đối → trả thư mục home.
- `logs_dir()` không đổi khi có con trỏ.
- `user_data_dir()` không tạo thư mục cấu hình đang thiếu.
- `set_configured_data_dir(None)` xoá con trỏ.
- `atomic_write_json`: thành công sau 1 lần `PermissionError`; raise sau khi lỗi đủ số lần thử, và không còn file `.tmp`.

---

## [x] T3 — `Libs/accounts.py`: registry account, profile, agent_state, migrate, khoá

Depends: T2

**Thiết kế** (spec 3.1, 3.2, 3.4):

**Hàm cookies:**
- Hàm module `normalize_cookie_payload(payload)`: chuyển **nguyên** logic từ `StreamKeyGeneratorWindow.normalize_cookie_payload` (`TiktokStreamKeyGenerator.py:5464-5511`) sang. Task này không sửa file chính.
- `load_cookie_entries(path)`: đọc `utf-8-sig` rồi normalize.

**Hằng số:**
- `PROFILE_KEYS`: các key per-account ở spec 3.1. 9 key live settings lấy từ `LiveSettings.from_config({}).as_config().keys()` để không bị lệch.
- `GLOBAL_KEYS = ("rapidapi_key", "signer_api_url", "suppress_donation_reminder", "ui", "last_account_id", "telegram_enabled", "telegram_chat_id")`.

**`class AccountStoreError(RuntimeError)`.**

**`class AccountStore(root)`:**
- `load()`: không có file → `[]`. JSON hỏng hoặc sai cấu trúc → `AccountStoreError`, **không ghi đè** file hỏng.
- `get(id)`.
- `next_proxy_port(accounts)`: số chẵn nhỏ nhất ≥ 19350 sao cho cả `p` và `p+1` không trùng `proxy_port` / `proxy_port+1` của account nào.
- `create(*, label="", username="", user_id="", cookies_source=None)`:
  - `id = uuid4().hex[:12]`; tạo `accounts/<id>/`.
  - Có `cookies_source`: validate bằng `load_cookie_entries` rồi `copy2` vào `accounts/<id>/cookies.json`.
  - `cookies_path = "accounts/<id>/cookies.json"`.
  - Label mặc định `f"Account {n}"`.
  - `proxy_port = next_proxy_port(...)`; `created_at` dạng ISO, chính xác tới giây.
  - Ghi registry kiểu read-modify-write bằng `atomic_write_json`.
- `update(id, **fields)`: id không tồn tại → `AccountStoreError`.
- `remove(id)`: bỏ khỏi registry; chuyển thư mục sang `accounts/_removed/<id>-<YYYYmmddHHMMSS>`.
- Đường dẫn cookies:
  - `cookies_path(account)` → đường dẫn tuyệt đối.
  - `relative_cookies_path(abs)` → tương đối, dùng dấu `/`, nếu nằm trong `root`; ngược lại giữ tuyệt đối.
- Profile:
  - `account_dir(id)`, `profile_path(id)`.
  - `load_profile(id)`: thiếu hoặc hỏng → `{}` (profile hỏng không được chặn việc mở app).
  - `save_profile`, `update_profile(id, **fields)` (read-modify-write).
- Agent state (spec D19): `agent_state_path(id)`, `load_agent_state(id)` (thiếu hoặc hỏng → `{}`), `save_agent_state(id, data)`.
- `ensure_migrated(config_path, default_cookies_path)` (spec 3.2):
  - Đã có registry: trả `load()`.
  - Chưa có: tạo account `"Account 1"` với `cookies_path` lấy từ config, hoặc `default_cookies_path` (**không copy** file). Profile = các `PROFILE_KEYS` có trong config, cộng `devices = device_records(config)` (lỗi thì dùng `{}`).
  - Không có config: tạo account rỗng.
  - Không bao giờ sửa `config.json`.

**`class AccountLock(lock_dir, name)`** (dùng `QLockFile`, `setStaleLockTime(0)`):
- `acquire() -> bool` (`tryLock(0)`), `release()`.
- `staticmethod is_locked_elsewhere(lock_dir, name)`.
- `default_lock_dir()` = `join(app_home_dir(), "locks")`.
- Tên khoá dùng cho agent là `account_id`; panel dùng `"panel"` (dùng ở T6, T7).

**Chỉ sửa:** `Libs/accounts.py` (mới), `tests/test_accounts.py` (mới).

**Kết quả:** Sir yêu cầu tự implement, không giao codex. `test_accounts` 19 test pass; reviewer Opus: sửa finding migrate dở dang (registry ghi sau cùng). Ghi chú: thiếu `config.json` thì tạo account rỗng đúng spec, kể cả khi `cookies.json` mặc định tồn tại.

**Verification:** `.venv\Scripts\python scripts\run_tests.py test_accounts`

Test cần có:
- Tạo account: cookies được copy, `cookies_path` là đường dẫn tương đối.
- Port: 19350, rồi 19352; xoá account ở giữa thì lấp lại chỗ trống.
- Migrate config cũ có `device_id`/`install_id` top-level + live settings → profile đúng, cookies không bị copy, `config.json` không đổi byte nào.
- Migrate khi không có config → 1 account rỗng.
- Registry hỏng → `AccountStoreError`, file không bị ghi đè.
- `remove` chuyển thư mục vào `_removed`.
- `update_profile` giữ nguyên key cũ.
- `save_agent_state`/`load_agent_state` đọc ghi qua lại được.
- Hai `AccountLock` cùng tên: cái thứ hai `acquire()` trả False; nhả cái đầu thì cái thứ hai lấy được.
- `normalize_cookie_payload` giữ hành vi cũ.

---

## [x] T4 — Panel gắn vào account đang chọn: tách config/profile, `switch_account`

Depends: T3

**Thiết kế** (spec 3.3, 3.7 mục 1), trong `TiktokStreamKeyGenerator.py`.

Ở task này cửa sổ **vẫn tự chạy proxy và heartbeat** như cũ. Việc chuyển sang agent làm ở T9. Vì vậy `switch_account` tạm thời bị từ chối khi `is_live`.

- `normalize_cookie_payload` / `load_cookie_entries_from_file` của cửa sổ chuyển sang gọi `Libs.accounts`.
- **`__init__(self, account_id=None)`**, trước `_build_ui`:
  - `self.account_store = AccountStore(dirname(CONFIG_PATH))`.
  - Gọi `ensure_migrated(CONFIG_PATH, DEFAULT_COOKIES_PATH)`.
  - Chọn account theo thứ tự: `account_id` nếu tồn tại → `last_account_id` → account đầu tiên.
  - Gán `self.account`, `self.account_id`.
  - `self.cookie_file_path = store.cookies_path(self.account)` (thay `:3312`).
  - Tiêu đề cửa sổ: `f"TikTok Stream Key Generator — {label}"`.
- **`load_config`**:
  - Global (`rapidapi_key`, `suppress_donation_reminder`, `ui`, `_config_extra`) đọc từ `config.json`.
  - Per-account đọc **chỉ** từ `store.load_profile(id)` (spec 3.3 "Bắt buộc"). Profile rỗng thì dùng mặc định như nhánh `FileNotFoundError` hiện tại.
  - Bỏ đọc `cookies_path` từ config.
- **`save_config`**:
  - Per-account: `store.update_profile(id, **profile_data)`.
  - Global: đọc lại `config.json` từ đĩa (thiếu/hỏng → `{}`), cập nhật key toàn cục và `last_account_id`, ghi `atomic_write_json(CONFIG_PATH, ...)`.
  - Không ghi `cookies_path` hay key per-account vào config nữa; key cũ đang có thì để nguyên.
  - Giữ thông báo lỗi `Could not save settings to ...`.
- **`set_cookies_path(path)`**: giữ khối reset hiện tại; lưu bằng `store.update(id, cookies_path=store.relative_cookies_path(new))`.
- **Ô cookies**: `cookies_path_edit.setReadOnly(True)`. Bỏ kết nối `editingFinished → apply_cookies_path_from_input`, và bỏ đoạn áp đường dẫn gõ tay trong `_save_workspace_settings`.
- **`browse_cookies_file`**:
  1. Validate file.
  2. Nếu account đang có cookies hợp lệ thì hỏi xác nhận trước khi thay.
  3. Copy vào `accounts/<id>/cookies.json`.
  4. `set_cookies_path`, rồi refresh thông tin account.
- **`import_studio_cookies`**: `output_dir = store.account_dir(self.account_id)` (thay `:5601`).
- **`apply_account_info`**: username/user_id khác registry thì `store.update(label="@"+username, username, user_id)` và cập nhật tiêu đề. Trùng `user_id` với account khác thì `show_info` một lần mỗi phiên.
- **`build_ffmpeg_proxy_command`**: `--config-path = store.profile_path(id)` (thay `CONFIG_PATH` ở `:5783`). Đảm bảo `save_config(show_message=False)` đã chạy trước khi khởi động proxy trong `generate_stream`; nếu luồng hiện tại thiếu thì thêm.
- **`switch_account(account_id) -> bool`**:
  - Từ chối khi `self._foreground_task` hoặc `self.is_live`.
  - Thứ tự: `save_config(show_message=False)` → dừng timer nền (chat/stats/audience/safety) → reset trạng thái chat/account/safety (giống khối reset trong `set_cookies_path`) → gán account mới → `load_config()` → cập nhật tiêu đề → `refresh_account_info`.
- **`main()`**: parse `--account <id>` ở nhánh GUI, truyền vào cửa sổ.
- **Cập nhật test cũ** đang đọc `config.json` để kiểm device/stream settings (`tests/test_client_modes.py:87,186,694`, `tests/test_device_setup.py:136,145,307,328,421`, `tests/test_live_settings.py:274`): chuyển sang đọc `accounts/<id>/profile.json`, qua helper `saved_profile()` trong `test_client_modes.py`. **Không nới** điều kiện assert.

**Chỉ sửa:** `TiktokStreamKeyGenerator.py`, `tests/test_client_modes.py`, `tests/test_device_setup.py`, `tests/test_live_settings.py`, `tests/test_account_binding.py` (mới).

**Verification:** `.venv\Scripts\python scripts\run_tests.py test_account_binding test_client_modes test_device_setup test_live_settings test_account_loading test_campaigns test_gui_responsiveness test_region_context`

Test mới:
- Config cũ: cửa sổ mở với đúng cookies và device cũ; `accounts.json` được tạo.
- `save_config`: key per-account vào profile, key global vào config; `custom_future_option` vẫn còn.
- Account thứ hai: `switch_account` nạp device rỗng (không kế thừa `device_id` top-level).
- `switch_account` bị từ chối khi `is_live=True`.
- `--config-path` = đường dẫn profile.
- `apply_account_info` cập nhật label trong registry.

**Kiểm tay:** `run.bat` với config cũ thật → account, cookies, device giữ nguyên.

**Kết quả:** `test_account_binding` (15 test mới) + `test_client_modes`, `test_device_setup`, `test_live_settings`, `test_account_loading`, `test_campaigns`, `test_gui_responsiveness`, `test_region_context`, cộng `test_studio_cookies`, `test_accounts`, `test_app_paths` pass. Ngoài danh sách "Chỉ sửa" phải sửa thêm `tests/test_studio_cookies.py` (`output_dir` nay là thư mục account; bỏ patch `_runtime_base_dir`) và `tests/test_gui_responsiveness.py` (mỗi `window()` xoá `accounts.json` + `accounts/` để mô phỏng config cũ). Test gõ tay đường dẫn cookies ở `test_device_setup` được thay bằng test `set_cookies_path` vì ô cookies nay chỉ đọc. Reviewer Opus: REQUEST CHANGES, đã sửa hết: `Stream.pc_profile` thay cho đọc device PC từ config.json; `switch_account` từ chối khi đang đăng ký device/khởi động proxy, xoá ô vi phạm/stats, reset và tự chạy đăng ký device cho account mới; kết quả audience/safety của account cũ bị bỏ; `_config_extra` chỉ giữ `ui`; `save_config` không ghi đè config khi đọc lỗi OSError; đăng ký trùng `user_id` cảnh báo mỗi phiên; `main()` bắt cả `OSError`.

---

## [x] T5 — `Libs/agent_protocol.py`: named pipe JSON-lines + mutex

Depends: T1

**Thiết kế** (spec 3.4 tên pipe, 3.6, D13, D17):

- **Tên pipe và hằng số:**
  - `user_tag()` = `sha1(getpass.getuser().encode()).hexdigest()[:8]`.
  - `panel_server_name()`, `agent_server_name(account_id)`.
  - `PROTOCOL_VERSION = 1`, `MAX_LINE_BYTES = 1 << 20`.
- **`JsonLineServer(QObject)(name, handler)`:**
  - `start() -> bool`: gọi `QLocalServer.removeServer(name)`, `setSocketOptions(UserAccessOption)`, rồi `listen`.
  - Mỗi kết nối đọc theo dòng; dòng vượt `MAX_LINE_BYTES` hoặc không phải JSON object thì đóng kết nối.
  - Mỗi request gọi `handler(cmd, args, reply)`. `reply(result=None, error=None)` gửi response đúng `id`; handler được phép gọi `reply` sau (bất đồng bộ).
  - Thiếu `cmd` hoặc `args` không phải dict → trả `ok:false` luôn.
  - `subscribe(conn)` đánh dấu kết nối; `broadcast(event, data)` gửi tới các kết nối đã subscribe.
  - `close()`.
- **`JsonLineClient(QObject)(name)`:**
  - `connect_to_server(timeout_ms) -> bool`.
  - `request(cmd, args, timeout_ms, callback)`: callback nhận `(result, error_str)`. Hết thời gian thì callback với `error="Timed out"`. Mất kết nối thì mọi request đang chờ nhận `error="Disconnected"`.
  - Signal `event_received(str, dict)`, `disconnected()`.
- **`send_once(name, cmd, args, timeout_ms) -> (result, error)`**: blocking (`waitForConnected` / `waitForReadyRead`). Chỉ dùng trong `main()` và test.
- **Mutex** `hold_running_mutex()`:
  - Windows: `ctypes.windll.kernel32.CreateMutexW(None, False, "TikTokStreamKeyGenerator.Running")`, giữ handle trong biến module.
  - Hệ điều hành khác: không làm gì.
- **Kiểm tra đầu vào**: payload luôn được coi là không tin cậy. Mọi lỗi parse chỉ đóng kết nối hoặc trả `ok:false`, **không bao giờ raise** ra event loop.

**Chỉ sửa:** `Libs/agent_protocol.py` (mới), `tests/test_agent_protocol.py` (mới).

**Verification:** `.venv\Scripts\python scripts\run_tests.py test_agent_protocol`

Test (server và client cùng tiến trình, tên pipe ngẫu nhiên, chờ bằng `QEventLoop` + `QTimer`):
- Request/response đúng `id`.
- Handler trả lời bất đồng bộ.
- `subscribe` + `broadcast` chỉ tới kết nối đã subscribe.
- Dòng không phải JSON → kết nối bị đóng, server vẫn sống.
- Request timeout.
- Server đóng → client nhận `disconnected` và request đang chờ nhận lỗi.
- `send_once` hoạt động.

**Kết quả:** `test_agent_protocol` 14 test pass. Reviewer (Opus) đã sửa xong: JSON lồng sâu (`RecursionError`) không còn lọt ra event loop; `reply` với kết quả không serialize được trả `Internal error` thay vì im lặng; `_forget`/`subscribe`/id bool của client được chặn. Tên pipe dùng dạng `TikTokStreamKeyGenerator-panel-<tag>` / `-agent-<tag>-<id>` (khác chữ trong spec 3.4 nhưng chỉ nội bộ, T6 trở đi gọi qua `panel_server_name()`/`agent_server_name()`). `reply.connection` là kết nối của request để handler gọi `subscribe`. `send_once` chỉ gọi được từ luồng không chạy server (test chạy nó ở thread riêng).

---

## [x] T6 — Thanh danh sách account + Manage accounts + panel chạy một bản

Depends: T4, T5

**Thiết kế** (spec 3.7 mục 1–2, 3.4 "Panel duy nhất", D10, D11, D14):

**`Libs/account_manager_ui.py`** — `AccountManagerDialog(AccentDialog)`, theo style `Libs/studio_import_ui.py` (`TableWidget`, `PrimaryPushButton`, `style_controls`):
- Tham số `store, current_account_id, lock_dir, on_use, parent`.
- Bảng 4 cột: Label, TikTok user, Cookies (`OK` / `Missing` / `Invalid`, dựa trên `load_cookie_entries`), Background (`Running` nếu `AccountLock.is_locked_elsewhere(lock_dir, id)`).
- Các nút:
  - `Add from cookies file…` → `store.create(cookies_source=...)`.
  - `Add from LIVE Studio…`:
    - Đọc danh sách nền bằng `BackgroundTask`/`Work`.
    - Mở `StudioImportDialog(accounts, output_dir=accounts/_staging/<token_hex(4)>)`.
    - Trùng `user_id` thì copy cookies vào account cũ + `update(cookies_path)` + báo; không trùng thì `store.create(label="@"+username, username, user_id, cookies_source=saved_path)`.
    - Luôn `rmtree(staging, ignore_errors=True)`.
  - `Add empty account`.
  - `Rename`.
  - `Remove`: từ chối nếu là account đang chọn hoặc agent đang chạy. Hộp xác nhận nêu rõ thư mục sẽ chuyển vào `accounts/_removed`.
  - `Use this account` → `on_use(id)`.
  - `Close`.

**`TiktokStreamKeyGenerator.py`:**
- **Thanh account**: `QListWidget` bên trái vùng làm việc (chèn vào layout chính đang chứa `account_panel`; giữ nguyên bố cục phần còn lại).
  - `refresh_account_list()`: mỗi dòng có label + trạng thái. Ở task này chỉ có `LIVE` (account đang chọn và `is_live`) hoặc `Offline`; T9 thay bằng trạng thái từ agent.
  - Chọn dòng → `switch_account`. Bị từ chối thì chọn lại dòng cũ.
- **Menu Account** (`:4256`): thêm "Manage accounts…" ở đầu, kèm separator.
- **Panel duy nhất** trong `main()`, nhánh GUI:
  1. `send_once(panel_server_name(), "activate", {"account_id": id_or_None}, 1500)`. Thành công → `return 0`.
  2. Lấy `AccountLock(default_lock_dir(), "panel")`. Thất bại (panel cũ đang treo) → `QMessageBox` báo "The app is already running." rồi thoát.
  3. `hold_running_mutex()`.
  4. Tạo cửa sổ; tạo `JsonLineServer(panel_server_name(), handler)`. Handler `activate` gọi `showNormal()`, `raise_()`, `activateWindow()`, và `switch_account` nếu có id.
  5. Khi thoát: `server.close()`, nhả lock.

**Chỉ sửa:** `Libs/account_manager_ui.py` (mới), `TiktokStreamKeyGenerator.py`, `tests/test_account_manager_ui.py` (mới).

**Verification:** `.venv\Scripts\python scripts\run_tests.py test_account_manager_ui test_account_binding test_fluent_menus test_agent_protocol`

Test (store trong thư mục tạm; patch `QFileDialog`, `MessageBox`, `read_studio_accounts`, `export_studio_account`):
- Add from file → tạo account, có dòng mới trong bảng.
- Remove chuyển thư mục vào `_removed`.
- Không remove được account đang chọn, hay account đang bị khoá.
- Studio import trùng `user_id` cập nhật account cũ, không tạo account mới.
- Thanh account: chọn dòng gọi `switch_account`.
- Handler `activate` gọi `switch_account` với đúng id.

**Kiểm tay:** mở app hai lần → chỉ có một panel, panel được đưa lên trước.

**Kết quả:** Verification + `test_client_modes/device_setup/live_settings/gui_responsiveness/studio_cookies/campaigns/account_loading` đều pass (`test_account_manager_ui` 14 test). Studio import dùng lại `StudioImportDialog` nguyên trạng nên không phải sửa file nào khác. Chưa kiểm tay mở app hai lần (cần chạy GUI thật).

---

## [x] T7 — `Libs/stream_agent.py`: agent chạy ngầm + `--agent`

Depends: T3, T5

**Thiết kế** (spec 3.4 "Agent khởi động/tự thoát", 3.5, 3.6 bảng lệnh agent, D12, D16, D18).

Chưa nối vào panel: panel vẫn chạy proxy riêng cho tới T9.

**`AgentDeps` (dataclass)**: các trường ở spec 3.5, do file chính tạo qua hàm `_agent_deps()`. Module **không import** `TiktokStreamKeyGenerator`.

**`class StreamAgent(QObject)(account_id, store, deps, server)`:**
- Trạng thái và snapshot theo spec 3.5; `snapshot()` trả dict thuần JSON.
- **Lệnh**: `hello`, `status`, `subscribe`, `start`, `pause`, `resume`, `end`, `shutdown`, đúng bảng ở spec 3.6.
  - Kiểm tra đầu vào của `start` theo spec.
  - `start` khi đang `starting`/`live`/`paused` → `ok:false "Already live"`.
- **Nhận `start`**:
  1. Đọc `profile.json` + registry.
  2. Tạo `Stream` qua `deps.stream_factory(cookies_path, device_type, device_profile)`.
  3. Gán `roomId`, `streamId`, `ownerUserId`, `streamUrl`, `multiStreamUrl` (như `apply_stream_outputs` `:6097` đang làm với stream).
  4. Khởi động proxy.
  5. Trả lời sau khi listener sẵn sàng.
- **Proxy** (chuyển nguyên từ các method liệt kê ở spec 3.5):
  - Cổng chính ưu tiên `account.proxy_port`, cổng dọc ưu tiên `proxy_port + 1` (giữ đoạn chống trùng cổng chính); bận thì `deps.pick_local_proxy_port`.
  - `--config-path = store.profile_path(id)`.
  - Log proxy có `_<account_id>` chèn trước phần mở rộng (`ffmpeg_proxy_<id>.log`, …).
  - Error report giữ nguyên hành vi cũ.
  - Health check mỗi 3s; proxy chết ngoài ý muốn → event `proxy_error` + `remote_end` (Telegram ở T10).
- **Heartbeat**:
  - Timer 5s, chuyển nguyên `send_anchor_heartbeat` / `on_anchor_heartbeat_finished`. Region lấy từ `priority_region` của session (không có `region_combo`).
  - 3 lần "already ended" → `ended_remotely`.
- **Pause/Resume/End**: chuyển nguyên các lời gọi API và các nhánh lỗi. `end` gặp "already ended" thì coi là thành công.
- **Không chặn event loop**: mọi lời gọi mạng chạy qua `BackgroundTask`. Heartbeat phải chạy đúng nhịp kể cả khi `end` đang chờ.
- **Theo dõi vi phạm**:
  - Timer 30s gọi `getViolationStatus(include_details=(n % 4 == 0))` qua `BackgroundTask`. Kết quả cập nhật `safety` và broadcast `safety`.
  - Hai hook `on_safety_result(safety)` và `on_remote_end(room_id, message)`, mặc định không làm gì. T10 cắm Telegram vào hai hook này.
- **Kết thúc live** (End / ended_remotely / proxy chết): dừng proxy và heartbeat, chuyển `lingering`, hẹn thoát sau 30 phút (huỷ nếu nhận `start` mới). Mỗi lần đổi trạng thái thì broadcast `state`.
- **Tự thoát**: không nhận `start` trong 120s đầu; hết thời gian `lingering`; hoặc nhận `shutdown`. Trước khi thoát: dừng proxy, nhả lock, `server.close()`, `QCoreApplication.quit()`.
- Log qua module `logging` vào `agent_<id>.log`, **mask URL** bằng `deps.mask_stream_url`.

**`run_agent(account_id, deps) -> int`:**
1. Kiểm `data_dir_available()` → mã 4.
2. Redirect stdout/stderr vào `logs/agent_<id>.log`.
3. `AccountLock(default_lock_dir(), id)`; thất bại → mã 3.
4. Account không tồn tại → mã 2.
5. `hold_running_mutex()`.
6. `QCoreApplication`, `JsonLineServer(agent_server_name(id))`, `StreamAgent`, rồi `exec()`.

**`TiktokStreamKeyGenerator.py` `main()`**: thêm nhánh `--agent --account <id>` → `return run_agent(id, _agent_deps())`, đặt **trước** khi tạo `QApplication`. Thêm `_agent_deps()`.

**Chỉ sửa:** `Libs/stream_agent.py` (mới), `TiktokStreamKeyGenerator.py` (chỉ `main()` + `_agent_deps()`), `tests/test_stream_agent.py` (mới).

**Verification:** `.venv\Scripts\python scripts\run_tests.py test_stream_agent test_agent_protocol test_accounts`

Test (fake `Stream`; patch phần khởi động proxy để trả listener giả; gọi trực tiếp method handler, không cần pipe thật):
- `start` sai đầu vào (room_id không phải số, URL không phải rtmp, dual layout với hai URL trùng nhau) → `ok:false`.
- `start` hợp lệ → state `live`, có `obs`, heartbeat timer chạy, cổng ưu tiên đúng `proxy_port`.
- `start` lần hai khi đang live → lỗi.
- Heartbeat "already ended" 3 lần → `lingering`, gọi `on_remote_end`, broadcast `ended_remotely`.
- `end` → `lingering`, **không** gọi `on_remote_end`.
- `shutdown` khi đang live → lỗi; khi `lingering` → thoát.
- Hẹn giờ 120s không có `start` → thoát (patch thời lượng).
- Log không chứa stream URL thật.

**Kiểm tay** (chạy từ source): `.venv\Scripts\python TiktokStreamKeyGenerator.py --agent --account <id>` → có `logs/agent_<id>.log`; tiến trình tự thoát sau 120s.

**Kết quả:** `test_stream_agent` 27 test + `test_agent_protocol` 14 + `test_accounts` 19 pass; `_agent_deps()` dựng được. `AgentDeps.stream_factory` nhận 4 tham số `(cookies_path, device_type, device_profile, pc_profile)`. Proxy chết khi đang live → agent phát event `proxy_error`, chuyển `lingering` và gọi `on_remote_end` (không phải `stopped_error`; `stopped_error` chỉ dành cho `start` thất bại, thoát sau 120s như `idle`). `--agent` rẽ nhánh trước khi tạo `QApplication`. Reviewer Opus: đã sửa error/`last_error`/event `proxy_error` giờ đều mask URL có chữ ký; cờ `_pending`/`_heartbeat_in_flight` chỉ xoá khi cùng generation; worker chụp ctx/session trên luồng chính; lượt kiểm vi phạm lúc `lingering` dùng room/region của buổi live vừa xong (D12). Lưu ý cho T9/T10: snapshot vẫn mang nguyên `stream_url`/`multi_stream_url` theo spec 3.5 (pipe chỉ mở cho cùng user Windows) nên panel không được log snapshot; `shutdown` cũng được chấp nhận ở `stopped_error`; khi API vi phạm lỗi, `getViolationStatus` trả list rỗng nên sau khi mạng hồi các vi phạm cũ có thể phát lại event `violation` (T10 chống trùng qua `agent_state`, T9 nên chống trùng thông báo). Chưa kiểm tay chạy `--agent` thật 120s.

---

## [x] T8 — `Libs/agent_client.py`: `AgentHub` phía panel

Depends: T3, T5

**Thiết kế** (spec 3.4 "Khởi động agent", 3.7 mục 3):

**`class AgentHub(QObject)(store, lock_dir, spawn=None)`:**
- Signal `agent_state_changed(account_id, snapshot)`, `agent_event(account_id, name, data)`, `agent_lost(account_id, last_snapshot)`.
- `snapshot(id)` → dict, hoặc `None` nếu không có agent.
- `poll()`, chạy theo timer 5s:
  - Với mỗi account chưa có client và `AccountLock.is_locked_elsewhere(lock_dir, id)` đúng: tạo `JsonLineClient`, kết nối, gửi `hello` (kiểm `protocol`) rồi `subscribe` + `status`.
  - Event `state` cập nhật snapshot và emit.
  - Mất kết nối khi snapshot đang `starting`/`live`/`paused` → emit `agent_lost`.
- `ensure_agent(id, callback)`: đã kết nối thì callback ngay. Chưa thì:
  1. `spawn(id)`. Mặc định dùng `QProcess.startDetached` theo spec 3.4: bản đóng gói chạy exe; chạy từ source thì dùng `pythonw.exe` cạnh `sys.executable` nếu có (không thì `sys.executable`) + abspath của file chính.
  2. Thử kết nối mỗi 200ms, tối đa 15s.
  3. `hello` OK → callback `(True, None)`; hết giờ → `(False, "Background stream process did not start.")`.
- `send(id, cmd, args, timeout_ms, callback)`: chưa có kết nối → callback lỗi ngay. Timeout mặc định: `start` 90s, lệnh khác 30s.
- `protocol` khác `PROTOCOL_VERSION` → snapshot có `"outdated": True`.
- `any_running()` → bool, kiểm theo lock (dùng cho T11).
- `live_accounts()` → danh sách id có snapshot `live`/`paused`.

**Chỉ sửa:** `Libs/agent_client.py` (mới), `tests/test_agent_client.py` (mới).

**Verification:** `.venv\Scripts\python scripts\run_tests.py test_agent_client test_agent_protocol`

Test (server giả bằng `JsonLineServer` với tên được patch qua `agent_server_name`; lock giả qua `lock_dir` tạm):
- `poll` kết nối được tới agent đang giữ lock, nhận snapshot từ event `state`.
- Server đóng khi đang `live` → `agent_lost`.
- `ensure_agent` gọi `spawn` rồi kết nối thành công; `spawn` không tạo server → lỗi sau timeout (patch timeout ngắn).
- `send` khi chưa kết nối → lỗi ngay.
- `protocol` khác → `outdated`.

**Kết quả:** `test_agent_client` 13 test + `test_agent_protocol` 14 pass. Quy ước cho T9: `snapshot(id)` là `None` khi chưa có agent hoặc chưa nhận trạng thái nào (đừng suy ra "đã sẵn sàng" từ nó, dùng `ensure_agent`); `agent_state_changed(id, {})` (dict rỗng) báo agent đã biến mất (kể cả thoát bình thường, `agent_lost` chỉ phát khi đang `starting`/`live`/`paused`); `ensure_agent` và `send` không có kết nối gọi callback **đồng bộ**, còn `send` có kết nối gọi callback bất đồng bộ; `ensure_agent` không `spawn` khi lock của account đã bị giữ; `hub.start()` = `poll()` ngay + timer 5s; `hub.close()` khi thoát panel (không phát `agent_lost`, không kết nối lại; agent vẫn chạy). Reviewer Sonnet: đã sửa `close()` phát `agent_lost` giả, vòng chờ `ensure_agent` chạy tiếp sau `close()`, lỗi `subscribe` bị bỏ qua. Chưa dùng được `QProcess.startDetached` thật trong test (chỉ test chọn `pythonw.exe` + đối số).

---

## [x] T9 — Nối panel với agent: bàn giao Go Live, Pause/Resume/End, bản sao trạng thái, xoá code proxy/heartbeat khỏi cửa sổ

Depends: T6, T7, T8

**Thiết kế** (spec 3.7 mục 3–9, D15, D16), trong `TiktokStreamKeyGenerator.py`:

- **Khởi tạo**: `self.agent_hub = AgentHub(store, default_lock_dir())`; nối signal; `poll()` ngay khi mở.
- **Thanh account**: trạng thái lấy từ `agent_hub.snapshot(id)` theo spec 3.7 mục 2, kèm số vi phạm (`safety.active_violation_count`); cập nhật khi nhận `agent_state_changed`.
- **Bản sao trạng thái**: `apply_agent_snapshot(snapshot)` cho account đang chọn:
  - Gán `is_live`, `is_paused`, `current_room_id`, `current_stream_id`, `current_anchor_id`, `stream_priority_region`, cùng các ô OBS (server/key ứng với `obs`).
  - Gọi `update_stream_controls` và `sync_polling_focus`.
  - Gọi khi nhận state, khi `switch_account`, và khi mở panel.
- **`switch_account`**: bỏ điều kiện chặn `is_live`; chỉ chặn khi có `_foreground_task`.
- **Go Live** (`generate_stream`):
  - Thay hai lời gọi `apply_stream_outputs(...)` (`:7066` nhánh Resume Existing, `:7151` nhánh tạo mới) bằng `yield from self.hand_off_to_agent(stream, priority_region, dual_layout, resumed)`, hoặc dạng tương đương với cơ chế generator của `@foreground`.
  - `hand_off_to_agent`:
    1. `ensure_agent`.
    2. `send("start", ...)` (trường dữ liệu theo spec 3.7 mục 4).
    3. `apply_agent_snapshot(result)`.
  - Lỗi: room vừa tạo (`resumed=False`) → `stream.endStream()` (bọc `Work`, bỏ qua lỗi "already ended"); `resumed=True` thì không End. Sau đó `show_error`, `set_stream_state(False)`.
  - Nhánh dual layout thất bại hiện có (`:7130-7145`, End room) giữ nguyên.
  - Account đang có agent `live`/`paused` → Go Live báo "This account is already live in the background." và dừng.
- **Pause/Resume/End**: thân `@foreground` gửi `pause`/`resume`/`end` qua `agent_hub.send`, chờ kết quả bằng `Work` + callback, rồi `apply_agent_snapshot` và `show_info`/`show_error` với thông điệp như cũ. Giữ điều kiện chỉ PC cho Pause/Resume.
- **`agent_lost`**: account đang chọn thì `set_stream_state(False)`. Báo lỗi đúng câu ở spec 3.7 mục 3, một lần cho mỗi lần mất.
- **`ended_remotely`** (event): với account đang chọn, giữ hành vi UI hiện có của `handle_stream_ended_remotely` (thông báo cho người dùng), nhưng **không** End thêm.
- **`set_stream_state`**: bỏ phần dừng proxy và khởi động heartbeat; giữ phần UI và polling.
- **Xoá khỏi cửa sổ** toàn bộ method và thuộc tính đã chuyển sang agent (danh sách ở spec 3.5 và 3.7 mục 7), gồm `apply_stream_outputs`, `start_ffmpeg_proxy`, `start_portrait_ffmpeg_proxy`, `stop_ffmpeg_proxy`, `check_ffmpeg_proxy_health`, `_launch_sei_proxy`, `build_ffmpeg_proxy_command`, `start_anchor_ping_loop`, `send_anchor_heartbeat`, `on_anchor_heartbeat_finished`, `sync_anchor_heartbeat_timer`, timer `anchor_heartbeat_timer` / `ffmpeg_proxy_watch_timer`, thuộc tính `ffmpeg_proxy_*` / `local_proxy_*`. Helper module-level mà `_agent_deps()` dùng thì **giữ lại**. `Libs/gui_tasks.py:144`: dừng heartbeat có điều kiện (`getattr(owner, "anchor_heartbeat_timer", None)`).
- **`closeEvent`**:
  - Có `agent_hub.live_accounts()` → hỏi theo spec 3.7 mục 8 ([Close panel] / [Cancel]).
  - Bỏ lời gọi `stop_ffmpeg_proxy`.
  - Giữ hành vi foreground task cũ.
- **Khoá thiết lập** khi account đang chọn có agent `starting`/`live`/`paused` (spec 3.7 mục 9): disable đổi device type, Device settings, Import cookies, đăng nhập lại.
- **Cập nhật test** đang gọi method đã xoá (`test_gui_responsiveness`, `test_mobile_dual_layout`, `test_error_reporting`, `test_client_modes`, `test_live_chat`, `test_live_settings`, `test_region_context`):
  - Test về proxy/heartbeat/error report thì chuyển ý nghĩa sang `tests/test_stream_agent.py` (cùng assertion trên `StreamAgent`).
  - Test về Go Live/Pause/End của cửa sổ thì dùng `AgentHub` giả (patch `ensure_agent`/`send`).
  - **Không xoá assertion** mà không chuyển đi đâu. Ghi trong commit message danh sách test đã chuyển.

**Chỉ sửa:** `TiktokStreamKeyGenerator.py`, `Libs/gui_tasks.py`, `tests/test_panel_agent.py` (mới), `tests/test_stream_agent.py`, cùng các file test kể trên.

**Verification:** `.venv\Scripts\python scripts\run_tests.py test_panel_agent test_stream_agent test_agent_client test_gui_responsiveness test_mobile_dual_layout test_error_reporting test_client_modes test_live_chat test_live_settings test_region_context test_account_binding test_account_manager_ui`

Test mới (`test_panel_agent`, hub giả):
- Go Live tạo mới → gọi `start` với đúng `room_id`/URL; snapshot được áp lên UI.
- `start` lỗi → `endStream` được gọi (room mới) / không được gọi (Resume Existing).
- `ensure_agent` lỗi → End room mới.
- End qua agent → UI về offline.
- `agent_lost` → thông báo một lần.
- `switch_account` được phép khi account khác đang live.
- `closeEvent` có live account → hỏi; bấm Cancel thì không đóng.

**Kiểm tay (bắt buộc, Sir làm cùng):**
1. Hai account Go Live → cổng 19350/19352.
2. Đóng panel → OBS vẫn đẩy được, TikTok vẫn live.
3. Mở lại panel → trạng thái đúng; End được.
4. Giết agent trong Task Manager → panel báo lỗi; Go Live lần sau hiện "Existing Live Room".

**Kết quả:** toàn bộ `scripts/run_tests.py` (28 module) pass; `test_panel_agent` 16 test mới. Diễn giải: các thuộc tính hiển thị `local_proxy_server_url/stream_key/active/starting`, `local_portrait_proxy_*`, `dual_layout_active`, `real_share_url` được **giữ** làm bản sao của snapshot (panel chỉ hiển thị, không chạy proxy); mọi process/timer/heartbeat/ping và các method proxy bị xoá. `agent_hub.start()` gọi ở `main()` (không phải `__init__`) để test không dò lock thật. Khi một foreground task đang chạy, state event chỉ đánh dấu `_agent_sync_pending` và được áp lại ở `after_foreground_task`. `AgentStub` trong `tests/gui_helpers.py` là hub giả dùng chung. Khoá Import cookies/Login/Browse khi `is_live` hoặc `local_proxy_starting`; device type/settings đã khoá sẵn qua `device_settings_busy`; `AccountManagerDialog.remove` đã chặn account đang chạy. Giới hạn đã biết: lỗi chữ ký RapidAPI (typed `HostedSignerError`) không đi qua pipe nên panel chỉ nhận thông điệp văn bản từ agent (không mở hộp thoại API quota riêng cho lỗi proxy/Pause/Resume/End do agent báo). Test đã chuyển: `test_error_reporting` (proxy_disk_error → `test_stream_agent::test_proxy_start_disk_error...` + `test_panel_agent::...goes_offline`; proxy_health → `test_proxy_health_reports_process_and_log...`; proxy_report_recovers_typed_cause → `test_failure_recovers_the_typed_cause...`; actual_proxy_child → `test_actual_proxy_child_transfers_type...`), `test_account_binding::test_proxy_command_points_at_the_account_profile` → `test_stream_agent` cùng tên, `test_mobile_dual_layout` (ánh xạ landscape/portrait → `test_stream_agent::test_dual_layout_pushes_landscape...`, URL phải khác nhau → `hand_off_to_agent`), `test_region_context` (→ `hand_off_to_agent`), `test_gui_responsiveness` (proxy shutdown → `test_stream_agent::test_proxy_shutdown_is_detached...`; heartbeat/ping unlock → `test_client_mode_unlocks_after_start_end_and_delayed_safety_completion` + `test_heartbeat_keeps_running_while_end_waits...`; listener startup responsive: agent chạy proxy ngoài panel nên không còn ở panel). Reviewer Opus: đã sửa `_close_after_task` dính sau Cancel (panel tự đóng không hỏi), số vi phạm trên thanh account không cập nhật (panel giờ nghe event `safety` của agent), thông báo trùng khi Resume gặp live đã kết thúc, thông báo `agent_lost` thừa khi đang bàn giao room mới, và `Add from LIVE Studio` không còn ghi đè cookies của account đang chạy ngầm. Còn tồn: nếu `start` quá 90s phía hub nhưng agent vẫn chạy tiếp thì room đã bị End (D16) trong khi agent có thể lên `live` rồi tự về `lingering` sau ~15s. Chưa kiểm tay 4 bước (cần Sir).

---

## [x] T10 — Cảnh báo Telegram (agent gửi, panel cấu hình)

Depends: T7, T9

**Thiết kế** (spec 3.8, D2, D4, D5, D9, D15, D19):

**`Libs/telegram_notify.py`** (mới):
- Hàm: `bot_token()`, `is_configured()`, `TelegramError`, `send_message`, `send_async`, `fetch_recent_chats`, `select_new_violations`, `violation_record_id(record)`.
  - `violation_record_id`: copy thuần logic của `_violation_record_id` `:4900`.
- Formatter, mỗi hàm có tham số `now=None`:
  - `format_violation_message(label, host, items, room_id, now=None)`.
  - `format_restricted_message(label, host, details, now=None)`.
  - `format_remote_end_message(label, host, room_id, message, now=None)`.
- `restricted_details(safety) -> (bool, list[str]) | None`: trả `None` khi `safety['raw']['create_info']` rỗng.
- Hostname lấy từ `socket.gethostname()`. Log lỗi vào `logs_dir()/telegram.log`.
- **Token chỉ dùng để dựng URL bên trong hàm gửi.** Mọi exception phải bọc thành `TelegramError` với message không chứa URL (tên lớp lỗi + mã HTTP + `description`).

**`Libs/stream_agent.py`**: lớp `TelegramAlerts(store, account_id, config_path)` cắm vào hai hook của agent:
- `on_safety_result`:
  - Vi phạm mới: lưu ID vào `agent_state` (giữ 200 ID cuối) **kể cả khi Telegram tắt**.
  - Bị hạn chế: chỉ khi `restricted_details` khác `None`; gửi khi chuyển False→True; lưu `telegram_last_restricted`.
- `on_remote_end`: gửi tin "TikTok kết thúc live".
- Đọc `telegram_enabled`/`telegram_chat_id` từ `config.json` **mỗi lần gửi**. Label lấy từ registry.

**`TiktokStreamKeyGenerator.py`**:
- Trang Settings **Notifications** (key `notifications`): checkbox, ô Chat ID, `Detect chat ID` (nền, hiện danh sách để chọn), `Send test message` (nền).
- Lưu/đọc `telegram_enabled` và `telegram_chat_id` cùng nhóm key toàn cục.
- Không có token → disable tất cả + caption. Panel **không** gửi cảnh báo vi phạm (D15).

**`scripts/build_release.py`** `nuitka_command`: thêm `--include-module=_telegram_secret` khi `ROOT/'_telegram_secret.py'` tồn tại; không có thì `print` cảnh báo.

**Chỉ sửa:** `Libs/telegram_notify.py` (mới), `Libs/stream_agent.py`, `TiktokStreamKeyGenerator.py`, `scripts/build_release.py`, `tests/test_telegram_notify.py` (mới), `tests/test_stream_agent.py`, `tests/test_release_build.py`.

**Verification:** `.venv\Scripts\python scripts\run_tests.py test_telegram_notify test_stream_agent test_release_build test_account_binding`

Test (patch `requests.post`/`get`; patch `bot_token` bằng token giả):
- Formatter đủ dòng và cắt ≤ 4000 ký tự.
- `select_new_violations` bỏ ID đã gửi và ID rỗng.
- 429 → thử lại 1 lần.
- Message lỗi không chứa token giả.
- Không có `_telegram_secret` → `is_configured()` False.
- `TelegramAlerts`:
  - Lần đầu có 1 vi phạm → gửi 1 lần và lưu ID; tạo lại `TelegramAlerts` (giả lập agent khởi động lại) với cùng ID → không gửi.
  - Telegram tắt → không gửi nhưng ID vẫn được lưu.
  - Restricted: chỉ gửi khi có `create_info` và trạng thái đổi False→True.
  - `on_remote_end` gửi đúng room id.
- `nuitka_command` có/không `--include-module` tuỳ theo file tồn tại.

**Kết quả:** `test_telegram_notify` (22 test, gồm cả `TelegramAlerts` với `AccountStore` thật), `test_release_build`, `test_stream_agent`, `test_account_binding`, `test_panel_agent` (+2 test lưu/đọc cấu hình Telegram và trang bị khoá khi không có token) đều pass. Test `TelegramAlerts` đặt trong `tests/test_telegram_notify.py` (không phải `test_stream_agent.py`) cho gọn; `tests/test_panel_agent.py` cũng được sửa. Reviewer (Opus) đã sửa: `on_remote_end` được bọc try/except trong `_finish_live` và `_label` rơi về account id khi registry khoá (tránh làm hỏng luồng kết thúc live); đọc `agent_state.json` lỗi tạm thời thì bỏ qua lần poll thay vì coi như "chưa gửi gì" (tránh gửi trùng hàng loạt), file hỏng thì coi là rỗng; `restricted_details` chỉ đánh giá khi `create_info` có ít nhất một khoá ban/block/locale (payload lỗi không đảo trạng thái); `send_message` dùng chung `_clip`; hộp chọn chat có parent là dialog Settings. Security-auditor đã sửa: `getUpdates` dùng `offset=-100` (lấy 100 update mới nhất, người lạ spam bot không làm Detect trả chat của họ), Detect luôn hỏi chọn chat kể cả khi chỉ có một, logger `urllib3` của agent đặt ERROR (cảnh báo của nó có thể ghi URL chứa token vào `agent_<id>.log`), nhãn trạng thái dùng PlainText. Đã chấp nhận: lưu ID trước khi gửi nên mạng lỗi đúng lúc gửi thì cảnh báo đó mất (chỉ có dòng trong `telegram.log`, không có hàng đợi gửi lại); lần chạy đầu sau nâng cấp các vi phạm đang active sẽ được gửi như "mới"; `_clip` đếm theo code point nên tin nhiều emoji astral có thể vượt 4096 UTF-16 của Telegram (chỉ ảnh hưởng độ tin cậy); `stream_agent.py:307` gửi lỗi resume đã `_mask` sang Telegram — cần xác nhận lỗi TikTok không chứa cookie. Rủi ro D2 (ai có exe đều lấy được token) nên dùng bot riêng và `/revoke` khi lộ. Chưa kiểm tay (cần Sir): chat ID thật + test message, End live từ TikTok khi panel đóng, `logs/telegram.log` không chứa token.

**Kiểm tay:**
- Nhập chat ID thật → `Send test message` tới được Telegram.
- Đóng panel khi đang live; giả lập TikTok tắt live bằng cách End từ TikTok LIVE Studio/app → Telegram nhận tin.
- `git status` không có `_telegram_secret.py`; `logs/telegram.log` không chứa token.

---

## [x] T11 — Đổi thư mục dữ liệu (OneDrive) + kiểm tra lúc khởi động

Depends: T6, T8

**Thiết kế** (spec 3.9):

**`Libs/accounts.py`** — `copy_data_dir(src_root, dst_root)`:
- `dst` đã có `config.json` hoặc `accounts.json` → `AccountStoreError`.
- Copy `config.json`, `accounts.json`, `campaign_views.json` (nếu có), và `accounts/` (`copytree(dirs_exist_ok=True, ignore=ignore_patterns("_staging"))`).
- Account có cookies nằm ngoài `accounts/<id>/` và file tồn tại → copy vào `dst/accounts/<id>/cookies.json` và sửa registry ở đích.
- `json.load` lại mọi file JSON đã copy để kiểm tra; lỗi thì raise.
- Không sửa gì ở `src`.

**`Libs/data_location_ui.py`** (mới): trang **Data** trong Settings gồm đường dẫn, `Change…`, `Open folder`, `Reset to default`, caption vị trí logs.

**Luồng `Change…` / `Reset`**: đúng 5 bước ở spec 3.9. Bước 1 dùng `agent_hub.any_running()`.

**`TiktokStreamKeyGenerator.py`:**
- `restart_panel(account_id)`: `server.close()` → nhả `panel.lock` → `QProcess.startDetached(..., ["--account", id])` (cùng cách spawn của `AgentHub`) → `QApplication.quit()`.
- `main()`, trước khi tạo cửa sổ: `data_dir_available()` sai → `QMessageBox` 4 nút (Retry / Choose another folder… / Use default folder / Exit), lặp cho tới khi có thư mục dùng được hoặc Exit.
- `_refresh_data_paths()`: gán lại global `CONFIG_PATH` và `DEFAULT_COOKIES_PATH`.
- Nhánh `--agent` đã trả mã 4 ở T7, không cần hộp thoại.

**Chỉ sửa:** `Libs/accounts.py`, `Libs/data_location_ui.py` (mới), `TiktokStreamKeyGenerator.py`, `tests/test_data_location.py` (mới).

**Verification:** `.venv\Scripts\python scripts\run_tests.py test_data_location test_accounts test_app_paths test_account_binding`

Test:
- `copy_data_dir` copy đủ file; cookies ở root nguồn được chuyển vào `dst/accounts/<id>/` và registry đích được sửa; nguồn không đổi.
- Đích đã có `config.json` → lỗi, đích không bị chạm.
- `_refresh_data_paths()` theo con trỏ mới.
- `Change…` bị từ chối khi `any_running()` đúng.

**Kết quả:** `test_data_location` (20 test), `test_accounts`, `test_app_paths`, `test_account_binding`, `test_panel_agent`, `test_client_modes` pass. `copy_data_dir` không bao giờ ghi đè: đích đã có `config.json`/`accounts.json`/`campaign_views.json` hoặc `accounts/` không rỗng đều bị từ chối; chỉ đọc lại các file JSON chính call này ghi (không quét cả thư mục đích, tránh đọc file OneDrive chưa tải); lỗi thì chỉ xoá những gì call tạo ra; cookies tuyệt đối trỏ vào thư mục cũ được đổi thành đường dẫn tương đối. Reviewer (Opus) đã sửa: hai lỗi trên; `_normalize_configured_path`/`_configured_cookies_path` lấy `DEFAULT_COOKIES_PATH` lúc gọi (không chụp lúc định nghĩa hàm); hộp thoại khởi động bắt `OSError` của `set_configured_data_dir` và hỏi lại; `restart_panel` báo lỗi khi không spawn được panel mới và đặt `_restarting` để `closeEvent` không hỏi/không từ chối lúc `QApplication.quit()`; nhánh "dùng dữ liệu có sẵn" kiểm tra `AccountStore(target).load()` trước khi đổi con trỏ; hộp thoại khởi động chuyển ra sau `panel_lock.acquire()` (lần mở thứ hai không đổi con trỏ dưới chân panel đang chạy). Còn tồn / ghi nhận: `relaunch_command` lặp lại logic spawn của `AgentHub` (task giới hạn file nên không tách helper chung); hộp thoại "Choose another folder…" chấp nhận thư mục rỗng (đúng spec, app sẽ tạo account trống ở đó); chưa kiểm tay với OneDrive thật.

**Kiểm tay:**
- Đổi sang thư mục OneDrive → panel tự khởi động lại, dữ liệu còn nguyên, logs vẫn ở cạnh exe.
- Đổi tên tạm thư mục OneDrive → mở app thấy hộp thoại 4 nút.

---

## [x] T12 — Bộ cài Inno Setup + `build.bat` + README

Depends: T10, T11

**Thiết kế** (spec 3.10, D8, D17):

- **`installer/TiktokStreamKeyGenerator.iss`** (mới):
  - Đúng các directive ở spec 3.10, **gồm `AppMutex=TikTokStreamKeyGenerator.Running` và `CloseApplications=no`**.
  - Giá trị mặc định khi không truyền vào: `#ifndef AppVersion` → `"0.0.0"`; `SourceDir` → `..\build\TiktokStreamKeyGenerator.dist`; `OutputDir` → `..\artifacts`.
  - Ngôn ngữ: `english` / `compiler:Default.isl`.
- **`scripts/build_release.py`**:
  - `find_iscc()` theo thứ tự ở spec; không tìm thấy → `RuntimeError` kèm hướng dẫn.
  - `build_installer(version)` gọi ISCC với `/DAppVersion=`, `/DSourceDir=`, `/DOutputDir=` và đường dẫn `.iss`.
  - Cờ `--installer` / `--installer-only`; không phải Windows → `SystemExit`.
  - `--installer-only` bỏ qua Nuitka, ffmpeg và smoke test, nhưng kiểm `executable_path()` tồn tại.
- **`build.bat`** (mới, root):
  - Tạo `.venv-build` (`py -3.11`, fallback `python`).
  - Cài `requirements-build.txt` khi venv mới tạo hoặc có `--update`.
  - Version lấy từ tham số, hoặc từ `_version.py`.
  - Gọi `build_release.py --version <v> --installer`, in đường dẫn bộ cài, `pause` khi lỗi.
  - Ghi chú trong file: lần build đầu Nuitka phải tải compiler, mất nhiều phút.
- **README** (tiếng Anh), thêm các mục:
  - **"Windows: build the installer"**: yêu cầu Inno Setup 6; `build.bat [version]`; output; cài per-user không cần admin; gỡ cài đặt giữ dữ liệu; bản build không ký nên SmartScreen sẽ cảnh báo; phải End mọi live trước khi cập nhật.
  - **"Accounts & background streams"**: Manage accounts; agent chạy ngầm; đóng panel thì live vẫn chạy; cổng OBS theo account; chi phí RapidAPI theo số account đang live.
  - **"Data folder (e.g. OneDrive)"**: logs ở lại cạnh exe; không mở cùng account trên hai máy cùng lúc.
  - **"Telegram alerts"**: tạo `_telegram_secret.py` với `TELEGRAM_BOT_TOKEN = "<your bot token>"` (**không ghi token thật**); gửi `/start` cho bot; dùng Detect chat ID.

**Chỉ sửa:** `installer/TiktokStreamKeyGenerator.iss` (mới), `build.bat` (mới), `scripts/build_release.py`, `tests/test_release_build.py`, `README.md`.

**Verification:**
- `.venv\Scripts\python scripts\run_tests.py test_release_build`. Test mới:
  - `find_iscc` đúng thứ tự ưu tiên (patch env, `os.path.isfile`, `shutil.which`); không tìm thấy → `RuntimeError`.
  - `build_installer` truyền đúng tham số cho ISCC (patch `subprocess.run`).
  - File `.iss` chứa `AppMutex=TikTokStreamKeyGenerator.Running` và `CloseApplications=no`.
- **Kiểm tay** (chạy nền vì lâu): `build.bat` → có `artifacts\TiktokStreamKeyGenerator-Setup-<v>.exe`.
  - Cài không hỏi quyền admin.
  - App mở được; Telegram test gửi được từ bản cài.
  - Cài lại khi app đang chạy → Setup yêu cầu đóng app.
  - Gỡ cài đặt → dữ liệu còn nguyên.

**Kết quả:** `test_release_build` (16 test, +4: thứ tự tìm `find_iscc`, tham số ISCC của `build_installer`, nội dung `.iss`, nhánh `--installer`/`--installer-only` của `main`) và full suite offline đều pass. `.iss` đã biên dịch thật bằng ISCC với thư mục giả (ra `TiktokStreamKeyGenerator-Setup-9.9.9.exe`). `run.bat` đã có sẵn từ trước nên không sửa. Reviewer (Sonnet) đã sửa: `build.bat` đặt `--version "%VERSION%"` trong ngoặc kép (tránh chạy lệnh chèn qua tham số); `main()` gọi `find_iscc()` ngay đầu khi có `--installer` để thiếu Inno Setup thì báo lỗi trước khi Nuitka chạy nhiều phút; README nói rõ đóng panel không dừng live nên Setup vẫn chờ tới khi mọi agent thoát, và cần Inno Setup 6.3+ (do `x64compatible`). Chưa kiểm tay (cần Sir, chạy lâu): `build.bat` thật, cài không cần admin, bản cài gửi được Telegram test, cài lại khi app đang chạy thì Setup đòi đóng app, gỡ cài đặt giữ dữ liệu.
