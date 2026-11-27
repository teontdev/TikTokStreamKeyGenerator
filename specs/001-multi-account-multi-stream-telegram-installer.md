# Spec 001 — Quản lý nhiều account, multi stream chạy ngầm, cảnh báo Telegram, chọn thư mục dữ liệu, đóng gói bộ cài

Ngày chốt: 2026-11-27 (bản 2 — đổi kiến trúc multi stream sang "panel + agent ngầm") · Phiên lập spec: Opus · Phiên implement: Sonnet (`/implement 001`)
Tasklist: `tasks/001-multi-account-multi-stream-telegram-installer.md`

## 0. Bối cảnh cho người implement (không cần đọc hội thoại gốc)

App là GUI PySide6: một file chính `TiktokStreamKeyGenerator.py` (~7.670 dòng) cộng thư viện trong `Libs/`. Hiện tại **1 cửa sổ = 1 account = 1 luồng stream**, và toàn bộ logic stream là method của class cửa sổ `StreamKeyGeneratorWindow` (`:3198-7334`).

Những gì người implement cần biết:

- **"Account" hiện chỉ là một file cookies JSON.** Đường dẫn nằm ở key `cookies_path` trong `config.json`. Đổi account = trỏ sang file khác (`set_cookies_path`, `:5521`; hàm này reset chat và trạng thái account khi đổi file).
- **`config.json` nằm cạnh exe**, vị trí do `Libs/app_paths.py:28` `user_data_dir()` quyết định. Hằng `CONFIG_PATH` (`:235`) và `DEFAULT_COOKIES_PATH` (`:236`) được tính **một lần lúc import**.
- **`save_config` (`:6574`) ghi mọi thứ vào một `config.json`**: thiết lập stream, device, `cookies_path`, `rapidapi_key`, `ui`. Ghi atomic (file `.tmp` rồi `os.replace`).
- **Device ID/Install ID dùng chung cho cả app**: một bộ cho PC, một bộ cho Mobile (`devices` trong config; `Libs/client_profiles.py` `device_records()` migrate các ID kiểu cũ nằm ở top-level).
- **Luồng Go Live** (`generate_stream`, `:6966-7175`, chạy qua `@foreground` ở `Libs/gui_tasks.py:135` = hộp thoại tiến trình, các bước mạng chạy ở thread nền):
  1. Gọi `getCreateRoomInfo` và `getContinuableStreamInfo`.
  2. Nếu TikTok báo đang có room cũ: hỏi người dùng **Resume Existing / End Existing** (`:7013-7096`).
  3. Nếu không có room cũ: `createStream` với dữ liệu lấy thẳng từ các ô nhập liệu.
  4. Gọi `apply_stream_outputs` (`:6097`): lưu `real_stream_url`, `real_multi_stream_url`, `current_room_id`, `current_stream_id`, `current_anchor_id`, `stream_priority_region`, rồi khởi động proxy.
  5. `set_stream_state(is_live=True)` rồi `start_anchor_ping_loop`.
- **Proxy OBS**: `start_ffmpeg_proxy` (`:5890`) và `start_portrait_ffmpeg_proxy` (`:5936`) chạy **tiến trình con SEI proxy** (`--sei-proxy`, `Libs/ffmpeg_sei_proxy.py`). OBS đẩy RTMP vào `rtmp://127.0.0.1:19350/live/obs`; proxy ký frame rồi đẩy lên TikTok. Cổng 19350 dành cho canvas ngang, 19351 cho canvas dọc (dual layout); cổng bận thì lấy ngẫu nhiên (`_pick_local_proxy_port`, `:2909`). `_launch_sei_proxy` (`:5826`) truyền `RAPIDAPI_KEY` qua biến môi trường và chờ log "waiting for OBS". Tiến trình con nhận `--config-path` và chỉ dùng nó để đọc profile mobile (`ffmpeg_sei_proxy.py:677-680`). `check_ffmpeg_proxy_health` (`:6012`) chạy mỗi 3s; proxy chết thì kết thúc trạng thái live. `stop_ffmpeg_proxy` (`:5983`) dọn tiến trình con ở thread nền.
- **Heartbeat** (`send_anchor_heartbeat`, `:6345`, timer 5s): **sống còn**. Ngừng giữa chừng thì TikTok tự đóng room. Ba lần liên tiếp nhận lỗi "already ended" thì phát `stream_ended_remotely` (`:6404`).
- **Pause/Resume/End** (`:7177-7313`): gọi `pauseStream` / `resumePausedStream` / `endStream` rồi cập nhật trạng thái. Pause/Resume chỉ bật cho device PC (`update_stream_controls`, `:6051`).
- **Theo dõi vi phạm**: timer 15s (60s khi cửa sổ không được focus) gọi `refresh_audience_safety` (`:5058`), từ đó gọi `Stream.getViolationStatus` (`:1919`). `apply_audience_safety` (`:5129`) phát hiện ID vi phạm mới thì chỉ nháy taskbar. Khi không focus, `create_info`/`room_info` không được gọi, nên cờ ban/block lúc đó luôn rỗng.
- **`Stream._request_json` ghi lại file cookies sau mỗi request** (`:1000`, gọi `save_cookies` ở `:568`). Cách ghi atomic, nên nhiều tiến trình cùng ghi không làm hỏng file; bên nào ghi sau thì thắng.
- **`BackgroundTask` / `Work` (`Libs/gui_tasks.py`)** là QObject + thread, chạy được dưới `QCoreApplication` (không cần cửa sổ).
- **Đóng gói**: `scripts/build_release.py` đã có Nuitka standalone (Nuitka 4.2.2), tải ffmpeg, chạy smoke test, nén zip, ra `build/TiktokStreamKeyGenerator.dist/`. Chưa có bộ cài, chưa có `.bat` ở root.
- **Máy Sir**: Python 3.11 (`py -3.11`), chưa có venv. **Inno Setup 6.7.3** ở `%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe` (không có Vietnamese.isl).
- **Test**: `unittest`, chạy bằng `scripts/run_tests.py`. Test cô lập dữ liệu bằng cách patch `gui.CONFIG_PATH` / `gui.DEFAULT_COOKIES_PATH` (`tests/test_client_modes.py:27-43`), nên **code mới phải tính đường dẫn dữ liệu từ `CONFIG_PATH` lúc gọi**. Có khoảng 28 chỗ trong 7 file test gọi trực tiếp các method stream/proxy/heartbeat của cửa sổ: `test_gui_responsiveness` (17), `test_mobile_dual_layout` (4), `test_error_reporting` (3), `test_client_modes`, `test_live_chat`, `test_live_settings`, `test_region_context` (mỗi file 1).
- Repo chưa có `AGENTS.md` / `docs/agent-memory/`, nên không có memory áp dụng.

## 1. Mục tiêu nghiệp vụ

1. **Quản lý nhiều account**: import và lưu nhiều account TikTok, chọn account để stream.
2. **Multi stream chạy ngầm**: nhiều account live cùng lúc trên một máy. Luồng live **không phụ thuộc giao diện**: đóng panel thì live vẫn chạy. Chỉ có **một panel** để thao tác và xem trạng thái mọi account.
3. **Cảnh báo Telegram** khi account bị vi phạm / bị hạn chế / bị TikTok tắt live, kể cả khi panel đã đóng.
4. **Chọn nơi lưu dữ liệu** (config, account, cookies), ví dụ OneDrive.
5. **Script đóng gói** exe (Nuitka) + bộ cài (Inno Setup) và script chạy app ở root.

## 2. Quyết định đã chốt (kèm lý do, phương án loại)

| # | Quyết định | Lý do | Phương án đã loại & vì sao |
|---|---|---|---|
| D1 | **Kiến trúc lai "panel + agent"**: một **panel** duy nhất (cửa sổ hiện có, thêm danh sách account) và mỗi account đang live có một **agent** chạy ngầm (cùng exe, `--agent --account <id>`, không cửa sổ). Agent chỉ giữ phần phải sống liên tục: **proxy OBS, heartbeat, Pause/Resume/End, theo dõi vi phạm, gửi Telegram**. Phần cần người thao tác vẫn ở panel và dùng lại code cũ: form Go Live, hộp thoại room cũ, đăng nhập QR, đăng ký device, chat, thống kê, khán giả. | Đóng panel không cắt live; Telegram vẫn chạy; một màn hình cho mọi account. Chỉ chuyển khoảng 600 dòng logic nằm ngoài giao diện; form và popup không phải viết lại. | *A. Nhiều cửa sổ* (bản 1 của spec): đóng cửa sổ là cắt live, Telegram chết theo cửa sổ, phải quản lý N cửa sổ. *B. Service đầy đủ*: phải gỡ 77 control và 103 popup khỏi class cửa sổ ~4.100 dòng, khối lượng gấp 2–3 lần, rủi ro hỏng tính năng cao. |
| D2 | **Token bot Telegram nằm trong `_telegram_secret.py` ở root, không commit** (bị `.gitignore` chặn qua mẫu `/_*.py`), được Nuitka biên dịch vào exe. File **đã được tạo sẵn** trên máy Sir. | Người dùng không phải nhập token; repo không lộ token. | *Ghi thẳng vào source*: token nằm vĩnh viễn trong lịch sử git. Rủi ro còn lại: ai có exe vẫn có thể moi token ra. |
| D3 | **Mỗi account có Device ID/Install ID riêng** (trong profile). Account migrate từ bản cũ giữ device cũ; account mới tự đăng ký device lần đầu. | Nhiều account live cùng lúc không bị TikTok thấy chung một thiết bị. | Dùng chung: dễ bị gắn cờ / xung đột heartbeat. |
| D4 | Telegram gửi cho 3 sự kiện: **vi phạm mới**, **chuyển sang bị hạn chế**, **live bị TikTok tắt**. | Sir chọn. | — |
| D5 | **Một chat ID chung** (Settings toàn cục). Tin nhắn ghi account + tên máy. Có nút "Detect chat ID" và "Send test message". | Một nhóm Telegram nhận cảnh báo của mọi account. | Chat ID theo từng account: chưa ai cần. |
| D6 | **Logs luôn ở thư mục cài app** (cục bộ), không đi theo thư mục dữ liệu. | Log ghi liên tục, đặt trên OneDrive thì sync liên tục. | — |
| D7 | Con trỏ thư mục dữ liệu là file `data_location.json` **cạnh exe**. | Phải biết dữ liệu ở đâu trước khi đọc được config. | Registry: khó test. |
| D8 | Bộ cài **per-user, không cần admin**, vào `%LOCALAPPDATA%\Programs\TikTokStreamKeyGenerator`. Gỡ cài đặt không xoá dữ liệu. | App ghi config/log cạnh exe. | Program Files: không ghi được. |
| D9 | UI mới viết **tiếng Anh**; **tin nhắn Telegram tiếng Việt**. | Nhất quán giao diện. | — |
| D10 | Menu Account của panel tác động lên **account đang chọn**. Thêm account mới chỉ làm ở **Manage accounts**. | Rõ ràng, tránh nhầm import vào account nào. | — |
| D11 | Gỡ account = chuyển thư mục vào `accounts/_removed/<id>-<thời điểm>`. | Khôi phục thủ công được. | Xoá hẳn. |
| D12 | **Agent chỉ chạy khi account live**, và **ở lại thêm 30 phút sau khi live kết thúc** để tiếp tục theo dõi vi phạm (TikTok hay ra quyết định vi phạm sau khi xét lại), rồi tự thoát. Account không live thì không có agent và không gửi Telegram. | Không tốn RapidAPI cho account đang nghỉ, vẫn bắt được vi phạm phát sinh ngay sau buổi live. | Agent chạy thường trực cho mọi account: mỗi account tốn request ký liên tục cả ngày. |
| D13 | Endpoint nội bộ = **named pipe** (`QLocalServer`/`QLocalSocket`), mỗi dòng một JSON, chỉ user hiện tại truy cập được (`UserAccessOption`). | Không mở cổng mạng: trang web độc hại không gọi được, không hiện hộp thoại firewall, Windows tự giới hạn quyền truy cập. | HTTP localhost: trình duyệt gọi được (rủi ro CSRF), phải thêm token xác thực. Chỉ đáng làm nếu sau này cần panel web/điện thoại. |
| D14 | **Panel chạy duy nhất một bản.** Mở exe lần hai thì đưa panel đang chạy lên trước rồi thoát. | "Một panel duy nhất". | — |
| D15 | **Chỉ agent gửi Telegram.** Panel vẫn tự poll vi phạm cho account đang xem (để hiển thị, giữ nguyên cơ chế cũ), chỉ nháy taskbar. | Một nơi gửi, tránh gửi trùng. | — |
| D16 | Agent không nhận bàn giao được (không khởi động / proxy lỗi) thì **panel tự End room vừa tạo** rồi báo lỗi. | Không để room treo trên TikTok. Room bị treo do panel crash giữa chừng vẫn xử lý được bằng hộp thoại "Existing Live Room" sẵn có ở lần Go Live sau. | — |
| D17 | Bộ cài dùng **`AppMutex`**: panel và agent tạo mutex `TikTokStreamKeyGenerator.Running`; Setup thấy mutex thì yêu cầu đóng app trước, **không tự giết tiến trình**. | Tự đóng app (`CloseApplications`) sẽ giết agent, tức là cắt live đang chạy. | `CloseApplications=yes`. |
| D18 | Code agent nằm trong `Libs/stream_agent.py` và **nhận các phụ thuộc từ file chính qua tham số** (class `Stream`, các helper ffmpeg/port/log), **không import `TiktokStreamKeyGenerator`**. | Trong bản Nuitka, file chính chạy dưới tên `__main__`. Import lại theo tên sẽ chạy toàn bộ module lần hai. | Import trực tiếp file chính. |
| D19 | Trạng thái Telegram (ID vi phạm đã gửi, đang bị hạn chế hay không) nằm trong `accounts/<id>/agent_state.json` và **chỉ agent ghi**. | Panel ghi `profile.json` khi lưu thiết lập; hai tiến trình cùng read-modify-write một file sẽ làm mất dữ liệu của nhau, dẫn tới gửi trùng Telegram. | Để chung trong `profile.json`. |

## 3. Thiết kế

### 3.1 Bố cục dữ liệu

Thư mục dữ liệu `D` = `user_data_dir()` (mặc định cạnh exe; có thể đổi sang OneDrive):

```
D/
  config.json        # chỉ thiết lập toàn cục (3.3); key cũ để nguyên
  accounts.json      # danh sách account
  accounts/<id>/
      profile.json      # thiết lập riêng của account (panel ghi)
      agent_state.json  # trạng thái Telegram (chỉ agent ghi)
      cookies.json      # hoặc cookies_<username>.json khi import từ LIVE Studio
  accounts/_removed/
  campaign_views.json
```

Cục bộ, cố định tại `app_home_dir()` (cạnh exe):

```
data_location.json   # {"data_dir": "<tuyệt đối>"}; không có file = dùng app_home_dir()
logs/                # mọi log, gồm agent_<id>.log và log proxy theo account
locks/<id>.lock      # agent đang giữ account (QLockFile)
locks/panel.lock     # panel đang chạy
```

`accounts.json`:

```json
{"version": 1, "accounts": [
  {"id": "3f9c0a1b2d4e", "label": "@shopabc", "username": "shopabc", "user_id": "7123...",
   "cookies_path": "accounts/3f9c0a1b2d4e/cookies.json", "proxy_port": 19350,
   "created_at": "2026-11-27T10:00:00"}
]}
```

- `id` = `uuid4().hex[:12]`.
- `cookies_path` **tương đối so với `D`** (dùng dấu `/`) nếu file nằm trong `D`; tuyệt đối nếu nằm ngoài (chỉ gặp ở account migrate trỏ ra ngoài).
- `proxy_port`: cổng OBS cố định của account. Cổng ngang = `p`, cổng dọc = `p+1`, với `p` là số chẵn nhỏ nhất ≥ 19350 mà cả `p` và `p+1` chưa account nào dùng. Mục đích: mỗi profile OBS chỉ cấu hình một lần. Cổng bận lúc live thì dùng cổng ngẫu nhiên như cũ, panel hiển thị cổng thực tế.

`profile.json` chứa đúng các key per-account mà `save_config` đang ghi:
- Stream: `title, game_tag_id, hashtag_id, priority_region, generate_replay, close_room_when_close_stream, age_restricted`.
- 9 key của `LiveSettings.as_config()`: `allow_gifts, allow_comments, content_disclosure, filter_comments, subscriber_only_chat, star_comments, filter_spam, filter_flagged, review_flagged`.
- Device và khác: `device_type, devices, device_id, install_id, dual_layout_supported, chat_notification_sound`.

`agent_state.json`: `{"telegram_notified_violation_ids": [... tối đa 200 ID gần nhất], "telegram_last_restricted": false}`.

### 3.2 Migrate từ bản cũ (tự động)

Chỉ chạy khi chưa có `accounts.json`:
- Tạo 1 account `label="Account 1"` với `cookies_path` = giá trị trong config cũ (hoặc `DEFAULT_COOKIES_PATH`). **Không copy file.**
- `profile.json` = các key per-account copy từ config cũ; `devices` lấy qua `device_records(config)`.
- Không xoá key nào trong `config.json`.
- Không có config cũ: tạo 1 account rỗng, `cookies_path = accounts/<id>/cookies.json`.
- Label đổi thành `@username` khi tải xong thông tin account lần đầu.

### 3.3 Tách cấu hình

- **Toàn cục** (`config.json`): `rapidapi_key`, `signer_api_url`, `suppress_donation_reminder`, `ui`, `last_account_id`, `telegram_enabled`, `telegram_chat_id`, và mọi key lạ đang có (giữ nguyên).
- **Per-account** (`profile.json`): danh sách ở 3.1.
- **Bắt buộc:** giá trị per-account **chỉ đọc từ `profile.json`**. Không merge `config.json` vào khi đọc device, vì `device_records()` sẽ kéo `device_id` top-level kiểu cũ sang account mới, phá D3.
- **Ghi `config.json`**: đọc lại file từ đĩa, chỉ cập nhật key toàn cục, ghi atomic.
- **Ghi `profile.json`**: `AccountStore.update_profile` (read-modify-write, atomic).
- Helper `atomic_write_json`: file tạm có PID trong tên; `os.replace` thử lại tối đa 5 lần, cách nhau 0.1s, khi gặp `PermissionError` (OneDrive/antivirus hay khoá file trong lúc sync).
- SEI proxy nhận `--config-path <profile.json của account>`. RapidAPI key vẫn lấy từ `config.json` qua `read_signer_config()` và biến môi trường `RAPIDAPI_KEY`.

### 3.4 Mô hình tiến trình

| Tiến trình | Lệnh | Vai trò | Khoá |
|---|---|---|---|
| Panel | `TiktokStreamKeyGenerator.exe [--account <id>]` | Giao diện duy nhất | `locks/panel.lock` + pipe `…panel` |
| Agent | `TiktokStreamKeyGenerator.exe --agent --account <id>` | Giữ luồng live của 1 account | `locks/<id>.lock` + pipe `…agent.<id>` |
| SEI proxy | `--sei-proxy …` (như cũ) | Con của agent | — |

- **Tên pipe**: `f"TikTokStreamKeyGenerator.{user_tag}.panel"` và `f"TikTokStreamKeyGenerator.{user_tag}.agent.{account_id}"`, với `user_tag = sha1(getpass.getuser()).hexdigest()[:8]` (tránh đụng giữa các user Windows trên cùng máy).
- **Panel duy nhất (D14)**: khi khởi động, panel thử kết nối pipe `…panel`. Kết nối được thì gửi `{"cmd": "activate", "args": {"account_id": <id hoặc null>}}` rồi thoát. Không kết nối được thì lấy `panel.lock` và mở `QLocalServer`. Panel nhận `activate` thì `showNormal()` + `raise_()` + `activateWindow()`, và chọn account nếu có id.
- **Khởi động agent** (panel làm, ngay trước khi bàn giao Go Live): `QProcess.startDetached(program, args)` để agent sống độc lập với panel.
  - Bản đóng gói: `program = _app_executable_path()`.
  - Chạy từ source: `program = pythonw.exe` cạnh `sys.executable` (nếu có, để không bật cửa sổ console), `args = [abspath(TiktokStreamKeyGenerator.py), "--agent", "--account", id]`.
  - Sau đó panel thử kết nối pipe mỗi 200ms, tối đa 15s, cho tới khi `hello` trả lời.
- **Agent khởi động**:
  1. Chuyển `sys.stdout`/`sys.stderr` sang `logs/agent_<id>.log`.
  2. Lấy `locks/<id>.lock`. Thất bại (đã có agent khác) thì thoát với mã 3; panel vẫn kết nối được tới agent đang chạy.
  3. Tạo mutex D17 (chỉ Windows, qua `ctypes` `CreateMutexW`).
  4. Mở `QLocalServer`, chạy `QCoreApplication`.
- **Agent tự thoát** khi một trong các điều sau xảy ra:
  - Không nhận lệnh `start` trong 120s đầu (panel crash trước khi bàn giao).
  - Hết 30 phút ở lại sau khi live kết thúc (D12).
  - Nhận lệnh `shutdown` khi không live.
  
  Trước khi thoát: dừng proxy (`reap_processes`), nhả khoá, đóng server.
- **Mutex D17** được tạo ở cả panel lẫn agent; Windows tự huỷ mutex khi tiến trình kết thúc.

### 3.5 Agent (`Libs/stream_agent.py`)

`run_agent(account_id, deps) -> int` được `main()` gọi. `deps` là dataclass `AgentDeps` do file chính truyền vào (D18):
- `stream_factory(cookies_path, device_type, device_profile)`: trả `Stream(...)`.
- `bundled_ffmpeg_path`, `pick_local_proxy_port`, `runtime_logs_dir`, `app_executable_path`, `runtime_base_dir`, `is_packaged_app`, `mask_stream_url`, `safe_log_tail`, `read_proxy_error`.
- Hằng: `LOCAL_PROXY_*`, `ANCHOR_STATUS_*`.
- Helper nhận diện lỗi: `is_already_ended_error`, `is_room_is_living_payload`.

`class StreamAgent(QObject)`: chuyển **nguyên logic** từ các method của cửa sổ sang, bỏ mọi thao tác giao diện:

| Logic trong agent | Nguồn trong file chính |
|---|---|
| Khởi động/dừng/kiểm tra proxy, kể cả dual layout và error report | `build_ffmpeg_proxy_command` `:5755`, `_launch_sei_proxy` `:5826`, `proxy_failure` `:5880`, `start_ffmpeg_proxy` `:5890`, `start_portrait_ffmpeg_proxy` `:5936`, `stop_ffmpeg_proxy` `:5983`, `check_ffmpeg_proxy_health` `:6012`, `wait_for_ffmpeg_proxy_listener` `:5732` |
| Heartbeat | `start_anchor_ping_loop` `:6338`, `send_anchor_heartbeat` `:6345`, `on_anchor_heartbeat_finished` `:6379`, `sync_anchor_heartbeat_timer` `:6191` |
| Pause / Resume / End | `pause_stream` `:7177`, `resume_stream` `:7217` (bỏ nhánh không có room_id: agent luôn có room), `end_stream` `:7276` |
| Theo dõi vi phạm | `getViolationStatus`: lấy danh sách vi phạm mỗi **30s**, lấy chi tiết (`include_details=True`) mỗi lần thứ 4 (khoảng 2 phút) để đánh giá trạng thái bị hạn chế |

- Giữ phong cách code bất đồng bộ bằng `BackgroundTask`/`Work`; bước nào trong cửa sổ đang dùng `yield Work(...)` thì trong agent đổi thành chuỗi callback hoặc generator chạy bằng một helper nhỏ (người viết chọn, nhưng **không được chặn event loop** — heartbeat phải chạy đúng nhịp kể cả khi End đang chờ mạng).
- Trạng thái session: `state` ∈ `idle | starting | live | paused | lingering | stopped_error`, `room_id, stream_id, anchor_id, priority_region, device_type, device_id, install_id, stream_url, multi_stream_url, share_url, dual_layout, obs` (list `{name: "primary"|"landscape"|"portrait", server_url, stream_key, port}`), `started_at, last_error, heartbeat_ok_at, safety` (`{status, active_violation_count, history_violation_count}`).
- Device/cookies: đọc `profile.json` + registry **một lần khi nhận `start`**. Đổi thiết lập trong panel giữa buổi live không ảnh hưởng buổi đang chạy.
- Proxy chết, heartbeat báo "already ended" 3 lần, hoặc End thành công: dừng proxy và heartbeat, chuyển `lingering`, phát event tương ứng, gửi Telegram nếu là "TikTok tắt live" (3.8). Ở trạng thái `lingering` vẫn theo dõi vi phạm.
- Ở `lingering` mà nhận `start` mới thì dùng lại agent (huỷ hẹn giờ thoát).
- **Không bao giờ ghi URL TikTok thật vào log** (dùng `mask_stream_url` như code hiện tại).

### 3.6 Giao thức pipe (`Libs/agent_protocol.py`)

- Mỗi thông điệp là một dòng JSON UTF-8 kết thúc bằng `\n`; dòng quá 1 MiB thì đóng kết nối.
- Request: `{"id": <int>, "cmd": "<tên>", "args": {...}}`.
- Response: `{"id": <int>, "ok": true, "result": {...}}` hoặc `{"id": <int>, "ok": false, "error": "<thông báo>"}`.
- Event (chỉ gửi tới kết nối đã `subscribe`): `{"event": "<tên>", "data": {...}}`.
- `PROTOCOL_VERSION = 1`.
- Module cung cấp:
  - `JsonLineServer(name, handler)`: bọc `QLocalServer`; gọi `removeServer(name)` trước `listen` để dọn pipe chết; dùng `UserAccessOption`.
  - `JsonLineClient(name)`: bọc `QLocalSocket`; có `request(cmd, args, timeout_ms, callback)` bất đồng bộ (callback nhận `(result, error)`) và signal `event_received(name, data)`, `disconnected()`.
  - `connect_blocking(name, timeout_ms)`: chỉ dùng trong `main()` cho bước kiểm tra panel duy nhất.
- Lệnh của **agent**:

| cmd | args | Kết quả / ghi chú |
|---|---|---|
| `hello` | — | `{protocol, app_version, account_id, pid}` |
| `status` | — | snapshot session (3.5) |
| `subscribe` | — | `{}`; từ giờ kết nối này nhận event `state` (snapshot mỗi khi đổi), `proxy_error` `{message}`, `ended_remotely` `{message}`, `violation` `{items: [summary...]}`, `safety` `{status, active_violation_count}` |
| `start` | `{room_id, stream_id, anchor_id, priority_region, stream_url, multi_stream_url, share_url, dual_layout, resumed}` | Kiểm tra đầu vào (room_id/stream_id là chuỗi số; URL bắt đầu `rtmp://` hoặc `rtmps://`; `dual_layout` thì hai URL phải khác nhau). Khởi động proxy, trả lời **sau khi listener sẵn sàng** (tối đa ~60s) với snapshot; lỗi trả `ok:false`. Thành công: heartbeat PREPARE gửi ngay. |
| `pause` / `resume` / `end` | — | Trả snapshot sau khi TikTok xác nhận. `end` gặp lỗi "already ended" thì coi là đã kết thúc. |
| `shutdown` | — | Chỉ khi `idle`/`lingering`, ngược lại `ok:false`. |

- Lệnh của **panel**: `activate` `{account_id}`.
- Panel phía client: timeout `start` 90s, các lệnh khác 30s. Trả lời có `protocol` khác `PROTOCOL_VERSION` (agent bản cũ còn chạy sau khi cập nhật) thì panel cảnh báo "Background stream is from an older version", nhưng vẫn cho `status`/`end`.

### 3.7 Panel

Panel là `StreamKeyGeneratorWindow`, có thêm:

1. **Gắn với account đang chọn** (giống bản 1): `AccountStore`, `switch_account`, tách `config`/`profile`, menu Account tác động lên account đang chọn (D10), ô cookies chỉ đọc. "Import cookies…" copy file vào `accounts/<id>/`; "Import from LIVE Studio…" xuất vào `accounts/<id>/`; `apply_account_info` cập nhật label/username/user_id trong registry và cảnh báo khi trùng `user_id`.
2. **Thanh danh sách account** bên trái vùng làm việc (`QListWidget`). Mỗi dòng: label + trạng thái `Offline / Starting / LIVE / Paused / Ending soon (monitoring) / Error`, kèm số vi phạm đang hiệu lực nếu > 0. Bấm vào dòng nào thì `switch_account` sang account đó.
   - `switch_account` được phép **cả khi account khác đang live** (luồng nằm ở agent). Chỉ bị chặn khi panel đang chạy foreground task.
3. **`AgentHub`** (trong `Libs/agent_client.py`, phía panel): giữ một `JsonLineClient` cho mỗi account có agent.
   - Mỗi 5s, thử kết nối các account chưa có kết nối (pipe cục bộ, rất rẻ); kết nối được thì `hello` + `subscribe`.
   - Cập nhật trạng thái từ event `state`. Mất kết nối khi đang `live`/`paused` thì đánh dấu `Error` và báo một lần: "The background stream for <label> stopped. Use Go Live to resume or end the existing room."
4. **Go Live**: `generate_stream` giữ nguyên tới lúc có `stream` (tạo mới hoặc Resume Existing). Hai chỗ đang gọi `apply_stream_outputs(...)` (`:7066`, `:7151`) đổi thành `hand_off_to_agent(stream, priority_region, dual_layout, resumed)`, gồm:
   1. `ensure_agent(account_id)`.
   2. `start` với dữ liệu lấy từ `stream` (`roomId, streamId, ownerUserId, streamUrl, multiStreamUrl, streamShareUrl`, priority region đã chuẩn hoá bằng `country_code`).
   3. Hiển thị `obs` trả về vào các ô kết nối OBS hiện có.
   4. Lỗi ở bước 1 hoặc 2: theo D16, gọi `stream.endStream` cho room vừa tạo (với room "Resume Existing" thì **không** End, chỉ báo lỗi), rồi `show_error`.
   
   Chạy trong `@foreground` như cũ; các lời gọi pipe được bọc thành `Work` chờ callback.
5. **Pause/Resume/End**: các nút gửi lệnh tới agent của account đang chọn (vẫn trong `@foreground`, nhãn như cũ), hiển thị kết quả bằng `show_info`/`show_error` như cũ.
6. **Trạng thái hiển thị là bản sao**: `is_live`, `is_paused`, `current_room_id`, `current_stream_id`, `current_anchor_id`, `stream_priority_region` của panel lấy từ snapshot của agent ứng với account đang chọn. `set_stream_state` của panel **không còn dừng proxy hay chạy heartbeat**. Chat, thống kê, khán giả, bảng vi phạm vẫn chạy ở panel cho account đang chọn, dựa trên bản sao này.
7. **Xoá khỏi panel** toàn bộ code proxy và heartbeat đã chuyển sang agent (bảng ở 3.5) cùng các thuộc tính/timer liên quan (`anchor_heartbeat_timer`, `ffmpeg_proxy_watch_timer`, `ffmpeg_proxy_*`, `local_proxy_*`). `@foreground` (`Libs/gui_tasks.py:144`) đang gọi `owner.anchor_heartbeat_timer.stop()`: đổi thành dừng có điều kiện (`getattr`), hoặc bỏ dòng đó.
8. **Đóng panel**:
   - Có account đang `live`/`paused`: hỏi "N LIVE stream(s) will keep running in the background. Reopen the app to control them." với [Close panel] / [Cancel].
   - Có foreground task: giữ hành vi cũ.
   - Agent không bị đụng tới.
9. **Thiết lập bị khoá khi account đang live** (đổi device type, device settings, thay cookies, gỡ account) cho account đang có agent ở `starting`/`live`/`paused`.

### 3.8 Telegram (`Libs/telegram_notify.py`, gọi từ agent)

- `bot_token()`: `from _telegram_secret import TELEGRAM_BOT_TOKEN` trong `try/except ImportError`, lỗi thì trả `""`.
- **Không bao giờ** in hoặc log token, hay URL chứa token. Thông báo lỗi chỉ gồm tên lớp lỗi, mã HTTP và `description` của Telegram (không dùng `str(exc)` của `requests` vì có thể chứa URL).
- `send_message(chat_id, text, *, timeout=10)`: POST `sendMessage` với `{chat_id, text, disable_web_page_preview: true}`, plain text. Gặp 429 thì chờ `retry_after` (tối đa 30s) rồi thử lại 1 lần. Lỗi thì raise `TelegramError`.
- `send_async(chat_id, text)`: chạy trong thread daemon; lỗi ghi vào `logs_dir()/telegram.log`.
- `fetch_recent_chats()`: gọi `getUpdates`, trả list `(chat_id, tên hiển thị)` không trùng, mới nhất trước.
- **Hàm format thuần**, tiếng Việt, cắt ≤ 4000 ký tự:
  - `⚠️ VI PHẠM MỚI — <label>`, `Máy: <hostname>`, `Thời gian: …`, mỗi vi phạm một dòng `- <summary>`, `Room: <room_id>`.
  - `⛔ ACCOUNT BỊ HẠN CHẾ — <label>` + các dòng chi tiết có giá trị (ban, advanced ban, block_status, giới hạn khu vực).
  - `🔴 LIVE BỊ TIKTOK KẾT THÚC — <label>` + room + thông điệp.
- `select_new_violations(records, summaries, notified_ids, id_func)`: hàm thuần, trả list `(id, summary)` chưa gửi.
- **Kích hoạt trong agent** (đọc `telegram_enabled`/`telegram_chat_id` từ `config.json` **mỗi lần gửi**, để Sir đổi trong panel là có hiệu lực ngay):
  - **Vi phạm mới**: ghép `active_violation_records` với `active_violation_summaries` (cùng thứ tự), lấy ID bằng cùng logic `_violation_record_id` (copy hàm thuần vào module). Gửi các mục chưa có trong `agent_state.telegram_notified_violation_ids`. **Luôn lưu** ID mới, kể cả khi Telegram đang tắt, để khi Sir bật lại không bị gửi dồn vi phạm cũ.
  - **Bị hạn chế**: chỉ đánh giá ở các lần poll có chi tiết, và chỉ khi `safety['raw']['create_info']` là dict khác rỗng. `restricted = ban_active or block_status not in (0, "0", None, "") or locale_restricted`. Gửi khi chuyển từ False sang True. Lưu giá trị mới mỗi khi đổi. (Không dùng `safety['status']`, vì trạng thái "Active violation" che mất "Restricted".)
  - **Live bị TikTok tắt**: khi heartbeat báo "already ended" 3 lần, hoặc proxy chết ngoài ý muốn. Không gửi khi chính Sir bấm End.
- **Panel — trang Settings "Notifications"**: checkbox `Send Telegram alerts`, ô `Chat ID`, nút `Detect chat ID`, nút `Send test message` (gửi từ panel, chạy nền). Build không có token thì disable tất cả + caption "This build has no Telegram bot token."

### 3.9 Thư mục dữ liệu (OneDrive)

`Libs/app_paths.py`:
- `app_home_dir()`: chính là thân hàm `user_data_dir()` hiện tại.
- `data_location_path()`, `configured_data_dir()`: đọc con trỏ, trả `None` nếu không hợp lệ.
- `user_data_dir()`: thư mục trong con trỏ nếu có, ngược lại `app_home_dir()`. **Không tự tạo thư mục được cấu hình** (ổ OneDrive chưa mount mà tạo thư mục rỗng thì Sir sẽ tưởng mất account).
- `data_dir_available()`, `set_configured_data_dir()`.
- `logs_dir()`: dựa trên `app_home_dir()`.
- `atomic_write_json()`.
- Nhánh macOS của `_runtime_logs_dir()` (file chính `:2867`): đổi `user_data_dir()` thành `app_home_dir()`.

Settings có trang **Data**: đường dẫn hiện tại, các nút `Change…` / `Open folder` / `Reset to default`, caption nêu vị trí logs.

Luồng `Change…`:
1. Từ chối nếu **có agent nào đang chạy** (kiểm `locks/<id>.lock` của mọi account): "Stop all background streams first."
2. Chọn thư mục. Trùng thư mục hiện tại thì bỏ qua.
3. Thư mục đích đã có `config.json`/`accounts.json`: hỏi có dùng dữ liệu ở đó không. Đồng ý thì chỉ đổi con trỏ. **Không bao giờ ghi đè.**
4. Thư mục đích chưa có dữ liệu: chạy `copy_data_dir(src, dst)`.
   - Copy `config.json`, `accounts.json`, `accounts/` (bỏ `_staging`), `campaign_views.json`.
   - Account có cookies nằm ngoài `accounts/<id>/` thì copy vào `dst/accounts/<id>/cookies.json` và sửa registry ở đích.
   - Đọc lại từng JSON đã copy để kiểm tra.
   - Lỗi: không đổi con trỏ, không xoá gì ở nguồn.
5. Ghi con trỏ, nhả `panel.lock`, đóng server panel, khởi động lại panel với `--account <id hiện tại>`, rồi `QApplication.quit()`.

Khi khởi động (panel và agent): nếu `data_dir_available()` sai:
- Agent: ghi log rồi thoát với mã 4.
- Panel: hộp thoại `Retry` / `Choose another folder…` (chỉ đổi con trỏ) / `Use default folder` / `Exit`.

Con trỏ đổi xong thì gọi `_refresh_data_paths()` để tính lại `CONFIG_PATH` và `DEFAULT_COOKIES_PATH`.

### 3.10 Đóng gói & script root

- **`run.bat`**: tạo `.venv` bằng `py -3.11` nếu chưa có, cài requirements, rồi `start "" .venv\Scripts\pythonw.exe TiktokStreamKeyGenerator.py %*` (có tham số `--update` để cài lại).
- **`build.bat [version]`**: tạo `.venv-build`, cài `requirements-build.txt`, lấy version từ tham số hoặc `_version.py`, chạy `scripts\build_release.py --version <v> --installer`.
- **`scripts/build_release.py`**:
  - `nuitka_command` thêm `--include-module=_telegram_secret` khi file tồn tại, ngược lại in cảnh báo.
  - `find_iscc()` tìm theo thứ tự: env `ISCC` → `%LOCALAPPDATA%\Programs\Inno Setup 6` → `%ProgramFiles(x86)%` → `%ProgramFiles%` → `which iscc`.
  - `build_installer(version)`.
  - Cờ `--installer` / `--installer-only`.
- **`installer/TiktokStreamKeyGenerator.iss`**:
  - `AppId={{283242E3-2C44-4ED3-B349-865D86842B7B}`, `AppName=TikTok Stream Key Generator`, `AppVersion={#AppVersion}`.
  - `DefaultDirName={localappdata}\Programs\TikTokStreamKeyGenerator`, `PrivilegesRequired=lowest`, `DisableProgramGroupPage=yes`.
  - `ArchitecturesAllowed=x64compatible`, `ArchitecturesInstallIn64BitMode=x64compatible`.
  - `OutputDir={#OutputDir}`, `OutputBaseFilename=TiktokStreamKeyGenerator-Setup-{#AppVersion}`.
  - `SetupIconFile=..\assets\app-icon.ico`, `UninstallDisplayIcon={app}\TiktokStreamKeyGenerator.exe`.
  - `Compression=lzma2`, `SolidCompression=yes`, `WizardStyle=modern`.
  - **`AppMutex=TikTokStreamKeyGenerator.Running`**, **`CloseApplications=no`** (D17).
  - `[Files]` copy đệ quy từ `{#SourceDir}`; `[Tasks]` desktopicon; `[Icons]`; `[Run]` chạy app sau khi cài (postinstall). Không có `[UninstallDelete]`.
- **README** (tiếng Anh): run from source, build installer, accounts & background streams, data folder, Telegram.

## 4. Ràng buộc & giả định

- Không đổi giao thức TikTok / cách ký request. Logic heartbeat, proxy, pause/resume/end **chuyển nguyên trạng** sang agent; không "cải tiến" trong spec này.
- Tính đường dẫn dữ liệu từ `CONFIG_PATH` lúc gọi (để test patch được).
- **Agent crash giữa buổi live = mất luồng** (giống cửa sổ crash hiện nay). Panel báo lỗi và Go Live lần sau sẽ hiện hộp thoại "Existing Live Room" để Resume/End. Không tự khởi động lại agent.
- Chi phí RapidAPI: mỗi agent tốn heartbeat 12 lần/phút + theo dõi vi phạm khoảng 2–4 request/phút. Panel còn poll thêm cho account đang xem khi đang focus (trùng với agent của account đó; chấp nhận).
- Panel và agent cùng ghi file cookies của account (atomic, bên ghi sau thắng); chấp nhận.
- Đăng nhập trình duyệt chỉ thực hiện từ panel (vốn chỉ có một panel).
- OneDrive không khoá dữ liệu giữa hai máy: không mở cùng account trên hai máy cùng lúc (ghi vào README).
- Cập nhật bằng bộ cài khi đang live: Setup yêu cầu đóng app; Sir phải End các live trước (D17).
- Bản build cục bộ không ký số, nên SmartScreen sẽ cảnh báo. Không đụng `.github/workflows/release.yml`.
- `_telegram_secret.py` có sẵn trên máy Sir. Build ở máy khác thì phải tự tạo file này (README ghi mẫu, **không** ghi token thật).

## 5. Tiêu chí nghiệm thu

1. Nâng cấp từ bản cũ: account cũ, cookies, device, thiết lập stream còn nguyên; `config.json` không mất key.
2. Manage accounts thêm được account từ file / LIVE Studio / rỗng; đổi tên; gỡ (thư mục chuyển vào `_removed`). Thanh danh sách account hiện trạng thái đúng.
3. Mở app lần hai thì panel đang chạy được đưa lên trước, không có panel thứ hai.
4. Hai account cùng Go Live: mỗi account một agent, cổng OBS riêng (19350 / 19352), log riêng (`agent_<id>.log`, `ffmpeg_proxy_<id>.log`). **Đóng panel thì cả hai vẫn live**; mở lại panel thấy đúng trạng thái và Pause/End được.
5. Agent không khởi động được hoặc proxy lỗi khi bàn giao: room vừa tạo bị End, panel báo lỗi. Giết agent giữa buổi: panel báo lỗi; Go Live lần sau hiện "Existing Live Room".
6. Account mới có device ID khác account cũ.
7. Telegram: nút test gửi được; vi phạm mới gửi đúng 1 lần (agent khởi động lại không gửi lại); hạn chế chỉ gửi khi chuyển trạng thái; TikTok tắt live có tin nhắn, Sir tự End thì không có; **panel đóng vẫn nhận tin**; agent vẫn theo dõi 30 phút sau khi live kết thúc. Token không xuất hiện trong log/lỗi; `git status` không bao giờ hiện `_telegram_secret.py`.
8. Đổi thư mục dữ liệu: thư mục trống thì copy rồi khởi động lại; thư mục có dữ liệu thì dùng luôn; có agent đang chạy thì bị từ chối; thư mục mất lúc khởi động thì hiện hộp thoại. Logs vẫn ở cạnh exe.
9. `build.bat` tạo `artifacts\TiktokStreamKeyGenerator-Setup-<v>.exe`; cài không cần admin; app đang chạy thì Setup yêu cầu đóng; gỡ cài đặt giữ dữ liệu. `run.bat` chạy app từ source.
