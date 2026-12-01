# Tasklist 005 — Proxy HTTP riêng cho từng tài khoản

Spec: `specs/005-per-account-http-proxy.md`

Memory áp dụng: `BUG-001` theo tinh thần mở rộng: không log, không in, không đưa vào thông báo lỗi bất kỳ chuỗi nào chứa mật khẩu proxy (URL proxy, giá trị `net_proxy` thô, biến `TTSKG_PUSH_PROXY`); chỉ được hiện `ip:port` qua `net_proxy.mask`. `BUG-002`: nếu cần hoãn lời gọi trên cửa sổ thì dùng `gui_tasks.single_shot(owner, ...)`.

## Quy ước
- Trạng thái: `[ ]` chưa làm · `[*]` đang làm · `[x]` xong.
- Commit:
  - Mỗi task 1 commit `005/T<n>: <mô tả>`.
  - Commit đầu tiên kèm spec và tasklist.
  - Chỉ stage file của task cùng tasklist. Không dùng `git add -A`, `git add .` hay `git commit -a`.
  - Cây làm việc đang có thay đổi chưa commit của việc khác (`Libs/signing_backend.py`, `Libs/client_profiles.py`, `Libs/reversetok_signer.py`, `Libs/_reversetok_crypto.py`, `_version.py`, `cookie.json`, `tests/test_client_modes.py`, `tests/test_mobile_dual_layout.py`…). Không stage chúng. Nếu task phải sửa `tests/test_client_modes.py` thì ưu tiên đặt test mới vào file riêng để khỏi lẫn.
- Test: `.venv\Scripts\python scripts\run_tests.py <module...>`. Viết test trước, phải fail trước khi sửa code.
- Quyết định bất biến (spec mục 2): chỉ HTTP CONNECT; định dạng `ip:port[:user:pass]`; proxy hỏng thì lỗi, **không có nhánh đi thẳng**; RapidAPI/Telegram/Updater không đụng tới.
- Mọi task đều đụng secret (mật khẩu proxy): reviewer để mặc định (Opus) và gọi thêm `security-auditor`, trừ T5 phần README.

## Tasks

- [x] **T1 — Module `net_proxy` và tra proxy theo chủ cookie** (spec 3.1, 3.2)
  - Kết quả: tự làm. `test_net_proxy` + `test_accounts` OK. Reviewer (Opus): APPROVE, đã áp gợi ý (port ASCII, `set_active` fail-closed: giữ giá trị hỏng để `active_url()` ném lỗi, test `mask` giá trị sai). Security-auditor: 1 Medium đã sửa (host chỉ nhận whitelist ASCII `[A-Za-z0-9._-]`, vì libcurl/urllib/websockets in nguyên URL proxy kèm mật khẩu khi không parse được host), 2 Low đã sửa (`parse` từ chối giá trị không phải chuỗi; `net_proxy: null` trong registry = không proxy).
  - Người viết: `implementer` effort `low`.
  - Chỉ sửa: `Libs/net_proxy.py` (mới), `Libs/accounts.py`, `tests/test_net_proxy.py` (mới), `tests/test_accounts.py`
  - `Libs/net_proxy.py`: `parse`, `to_url`, `mask`, `set_active`, `active_url`, `apply(session, text=None)` đúng chữ ký và quy tắc ở spec 3.1. Không import Qt.
    - `parse`: `split(':', 3)` ra 2 hoặc 4 phần; port 1–65535; host không rỗng, không có khoảng trắng, `/`, `@`; thông báo `ValueError` không chứa giá trị nhập.
    - `apply`: `text=None` dùng mặc định tiến trình; `text=''` nghĩa là không proxy cho phiên này dù mặc định có. Ở task này `apply` chỉ cần đặt `session.proxies`; T2 xác nhận lại với `curl_cffi` thật và sửa nếu cần.
  - `Libs/accounts.py`: thêm `AccountStore.net_proxy_for_cookies(path)` (so đường dẫn bằng `normcase(abspath(...))`; khớp trả `account.get('net_proxy', '')`, không khớp trả `None`). Không đổi `_new_account`.
  - Test: spec mục 4, điểm 1 và 2.
  - Verification: `run_tests.py test_net_proxy test_accounts`

- [x] **T2 — Kênh API: mọi phiên TikTok đi qua proxy của tài khoản** (spec 3.3) · Depends: T1
  - Kết quả: implementer (high) + phiên chính. Verification OK: `test_net_proxy test_net_proxy_http test_accounts test_account_binding test_client_modes test_region_context test_device_setup` (`test_stream_agent` chạy cùng T4). Reviewer (Opus): APPROVE, đã thêm test fail-closed ở `Stream`. Security-auditor: Medium đã sửa (regex host chặn `.`, `..`, `a..` vì libcurl in nguyên URL proxy kèm mật khẩu), Low đã sửa (`net_proxy_for_cookies` ném `AccountStoreError` khi hai tài khoản chung file cookie mà proxy khác nhau). Giới hạn đăng nhập trình duyệt, ảnh emote, cookie dùng chung ghi vào spec mục 5. Chưa làm (gợi ý reviewer, mức thấp): đặt lại `trust_env=True` khi `apply(session, '')`; test nhánh `requests` dự phòng.
  - Người viết: `implementer` effort `high` (danh tính tài khoản, secret, nhiều điểm gọi).
  - Chỉ sửa: `TiktokStreamKeyGenerator.py`, `Libs/device_gen.py`, `Libs/domain_routing.py`, `Libs/mobile_device_gen.py`, `Libs/stream_agent.py`, `Libs/net_proxy.py`, `tests/test_net_proxy_http.py` (mới), `tests/gui_helpers.py` (proxy giả, nếu đặt ở đây)
  - Bốn hàm `_new_http_session()` (`TiktokStreamKeyGenerator.py:139`, `Libs/device_gen.py:27`, `Libs/domain_routing.py:12`, `Libs/mobile_device_gen.py:253`) gọi `net_proxy.apply(session)`.
  - `_http_get` (`TiktokStreamKeyGenerator.py:145`) truyền proxy mặc định khi có.
  - `Stream.__init__` (`:532`): tính `self.cookies_path` trước khi tạo phiên; tra `net_proxy_for_cookies`; áp proxy **trước** `build_common_headers(self.s)`; đặt `self.proxy_url`. Chi tiết và trường hợp `''` so với `None` ở spec 3.3.
  - GUI: `set_active` lúc khởi động và trong `switch_account` ngay sau `:5910`.
  - Agent: `set_active` trong `run_agent` sau `store.get(account_id)` (`Libs/stream_agent.py:751-754`).
  - Không sửa `Libs/signers.py`, `Libs/XFrameSign.py`, `Libs/telegram_notify.py`, `Updater.py`.
  - Test: spec mục 4, điểm 3. Proxy giả trả 503; khẳng định nhận được `CONNECT example.invalid:443` kèm `Proxy-Authorization` cho cả bốn hàm tạo phiên; lời gọi phải lỗi; chuỗi lỗi không chứa mật khẩu. Nếu `curl_cffi` không nhận `session.proxies` thì sửa `net_proxy.apply` cho tới khi test này pass.
  - Verification: `run_tests.py test_net_proxy test_net_proxy_http test_client_modes test_stream_agent test_account_binding test_region_context test_device_setup`
  - Lưu ý: `test_client_modes` đang có thay đổi chưa commit của việc khác; nếu nó fail vì lý do không liên quan thì ghi rõ trong Kết quả, không sửa hộ.

- [x] **T3 — Kênh chat WebSocket qua proxy** (spec 3.4) · Depends: T2, T4
  - Kết quả: tự làm. Verification OK: `test_live_chat` (40). Reviewer (Opus): APPROVE, đã thêm test lỗi proxy không lộ mật khẩu ra status. Security-auditor: lỗi chức năng (websockets `proxy=` không giải mã `%xx` → mật khẩu có ký tự đặc biệt bị 407 mãi) đã sửa bằng `open_upstream` + `sock=`; Low (`getattr` mặc định rỗng = đi thẳng) đã sửa bằng `stream.proxy_url`. Re-review T4 xác nhận `live_chat` dùng `open_upstream` đúng; websockets tự đóng `sock` khi handshake lỗi (`sync/client.py:375-377`).
  - Người viết: tự làm (khoảng 5 dòng).
  - Chỉ sửa: `Libs/live_chat.py`, `tests/test_live_chat.py`
  - `Libs/live_chat.py:427`: khi `stream.proxy_url` khác rỗng, tự mở đường ống CONNECT bằng `rtmp_tunnel.open_upstream(proxy_url, host, 443, False)` rồi truyền `sock=` cho `self.connector(...)`; rỗng thì không truyền `sock`/`proxy`. Không dùng `proxy=` của websockets vì nó không giải mã `%xx` trong user/pass (mật khẩu có `@ : / …` sẽ bị 407 mãi) — security-auditor phát hiện khi review. Đọc `stream.proxy_url` trực tiếp (không `getattr` mặc định rỗng) để thiếu thuộc tính thì lỗi chứ không đi thẳng.
  - Test: spec mục 4, điểm 4.
  - Verification: `run_tests.py test_live_chat`

- [x] **T4 — Đường hầm RTMP qua proxy cho ffmpeg đẩy video** (spec 3.5) · Depends: T1
  - Kết quả: implementer (high) + phiên chính (phần agent). Verification OK: `test_rtmp_tunnel test_stream_agent test_mobile_dual_layout test_error_reporting test_release_build test_live_chat`; test tích hợp ffmpeg **có chạy** (không skip): server RTMP tối giản ghi lệnh `connect`, so `app`/`tcUrl` đẩy thẳng và qua đường hầm cho `/game/key`, `/game/key?sign=..`, `/a/b/key` → khớp. Lệch spec: `tcurl` luôn ghi port (`rtmp://h:1935/game`) vì ffmpeg `rtmpproto.c` luôn ghi port. Reviewer (Opus) vòng 1 REQUEST CHANGES (tcurl thiếu port, test tích hợp không chứng minh parity, thiếu test nối env→Tunnel) → đã sửa, vòng 2 APPROVE. Security-auditor: 2 Low đã sửa (`main()` pop `TTSKG_PUSH_PROXY` để ffmpeg con không kế thừa mật khẩu; `Tunnel` chỉ nhận đúng 1 client rồi đóng listener). Thêm keepalive TCP cho upstream, `shortcut:` cho SSLSocket dùng chung 2 luồng (rtmps) và không half-close. Còn tồn (có từ trước, ngoài phạm vi): log SEI và `sei_proxy_boot.log` ghi nguyên URL đẩy có chữ ký.
  - Người viết: `implementer` effort `high` (socket, luồng, TLS, fail-closed).
  - Chỉ sửa: `Libs/rtmp_tunnel.py` (mới), `Libs/ffmpeg_sei_proxy.py`, `Libs/stream_agent.py`, `Libs/release_smoke.py`, `tests/test_rtmp_tunnel.py` (mới), `tests/test_stream_agent.py`
  - `Libs/rtmp_tunnel.py`: `push_target`, `open_upstream`, `Tunnel` theo spec 3.5. Chỉ thư viện chuẩn. Không có nhánh nối thẳng tới TikTok trong bất kỳ trường hợp lỗi nào.
  - `Libs/ffmpeg_sei_proxy.py`: `ffmpeg_push_cmd(ffmpeg, output_url, tcurl=None)` chèn `-rtmp_tcurl` trước URL đầu ra; `output_factory` (`:588`) đọc `TTSKG_PUSH_PROXY`, tạo `Tunnel`, đóng trong `finally` của `_relay_once` (`:612`); ghi dòng `[tunnel] push via proxy <ip:port>`.
  - `Libs/stream_agent.py`: đặt hoặc xóa `TTSKG_PUSH_PROXY` trong `env` (`:477-482`); nhánh ffmpeg trần (`:425-427`) ném `RuntimeError` khi tài khoản có proxy.
  - `Libs/release_smoke.py:25`: thêm `net_proxy`, `rtmp_tunnel`.
  - Test: spec mục 4, điểm 5 và 6, gồm test tích hợp với ffmpeg thật (tìm ffmpeg bằng `bundled_ffmpeg_path` hoặc `build/TiktokStreamKeyGenerator.dist/bin/ffmpeg.exe`; không thấy thì skip và ghi rõ trong Kết quả là đã skip).
  - Nếu test tích hợp cho thấy quy tắc tách `app`/`tcurl` trong spec không khớp ffmpeg thì sửa `push_target` theo hành vi thật của ffmpeg và ghi lại lệch spec trong Kết quả.
  - Verification: `run_tests.py test_rtmp_tunnel test_stream_agent test_mobile_dual_layout test_error_reporting`

- [x] **T5 — Giao diện đặt proxy, nút Check IP và README** (spec 3.6, 3.6b, 3.7) · Depends: T2
  - Kết quả: implementer (low) + phiên chính (dòng `_bind_account_proxy(fresh)` trong `reload_current_account`). Verification OK: `test_net_proxy test_account_manager_ui test_account_binding test_gui_responsiveness`. Reviewer (Opus): APPROVE; đã sửa câu README hứa "không bao giờ hiện mật khẩu" (hộp Proxy… hiện nguyên chuỗi theo spec), kiểm `is_running` lần nữa sau hộp nhập (D7). Security-auditor: 0 Medium+; đã sửa Low `check_exit_ip` raise ngoài khối `except` (không giữ `__context__` có frame chứa mật khẩu, mẫu BUG-001), Low proxy nhỏ giọt treo Check IP khóa nút đóng hộp thoại (Check IP dùng cờ `checking` riêng, không dùng `busy`), thêm assert `trust_env=False` khi đi thẳng. Fix sau review của Sir: hộp Proxy… hiện chữ thường theo yêu cầu Sir (đã thử che mật khẩu, Sir bỏ vì cần sửa được); xóa proxy đang có phải xác nhận Yes (mặc định No). Thêm dòng "Net Proxy" ở màn hình LIVE: ip:port của proxy + IP ra (tự kiểm khi gắn tài khoản có proxy; tài khoản không proxy chỉ kiểm khi bấm Check IP).
  - Người viết: `implementer` effort `low`.
  - Chỉ sửa: `Libs/account_manager_ui.py`, `Libs/net_proxy.py`, `TiktokStreamKeyGenerator.py`, `tests/test_account_manager_ui.py`, `tests/test_net_proxy.py`, `README.md`
  - Cột **Proxy** (chỉ `ip:port` qua `mask`) và nút **Proxy…** theo mẫu `rename` (`Libs/account_manager_ui.py:146`). Nút tắt khi tài khoản đang Running (`is_running`, `:87`).
  - `net_proxy.check_exit_ip` và nút **Check IP** theo spec 3.6b: chạy nền bằng `BackgroundTask`, `busy` trong lúc chạy, kết quả hiện ở `status_label` qua `self.say`.
  - Cửa sổ chính gọi lại `net_proxy.set_active(...)` cho tài khoản đang chọn sau khi hộp thoại quản lý tài khoản đóng.
  - README: cách đặt proxy, định dạng, proxy hỏng thì lỗi chứ không đi thẳng, RapidAPI/Telegram đi thẳng, không sửa được khi đang Running, các giới hạn ở spec mục 5.
  - Test: spec mục 4, điểm 7 và 7b.
  - Verification: `run_tests.py test_net_proxy test_account_manager_ui test_account_binding test_gui_responsiveness`

- [ ] **T6 — Nghiệm thu thực tế và ghi memory** (spec mục 4 điểm 8) · Depends: T2, T3, T4, T5
  - Người làm: Sir live thử; phiên chính ghi memory.
  - Sir: đặt proxy cho một tài khoản phụ, đăng nhập, lên live, mở chat. Trên NAS xem log 3proxy: phải thấy kết nối cổng 443 (API, chat) và cổng RTMP (video) từ máy này. Sau đó tắt 3proxy giữa live: app phải báo lỗi và không còn kết nối nào tới TikTok từ IP nhà.
  - Nếu TikTok từ chối luồng video qua đường hầm: dừng, ghi log `ffmpeg_proxy_sei_<account>.log` (đã che URL) vào Kết quả, không tự thêm đường lui đi thẳng.
  - Khi đạt: tạo `docs/agent-memory/decisions/DEC-003-...md` (proxy mạng theo tài khoản: chỉ HTTP CONNECT, fail-closed, hai lớp gắn proxy, mật khẩu chỉ đi qua biến môi trường) và thêm một dòng vào `Agent memory index` trong `AGENTS.md`.
  - Chỉ sửa: `docs/agent-memory/decisions/DEC-003-*.md` (mới), `AGENTS.md`
  - Verification: Sir xác nhận kết quả live.
