# Spec 002 — Giảm số request RapidAPI (signer)

Ngày lập: 2026-11-27 · Phiên lập spec: Opus · Phiên implement: Sonnet (`/implement 002`)
Tasklist: `tasks/002-reduce-rapidapi-usage.md`
Phụ thuộc: spec 001 đã xong (kiến trúc panel + agent ngầm, commit tới `429f1a5`).

## 0. Bối cảnh cho người implement (không cần đọc hội thoại gốc)

### 0.1 Vì sao phải giảm
Mọi request gửi TikTok (trừ Android) đều cần bộ chữ ký `x-argus`/`x-ladon`/`x-gorgon`/`x-khronos`. App **không tự ký**, mà gọi signer trên RapidAPI: mỗi lần `Libs/signers.py:231` `signature_headers()` chạy là **1 request RapidAPI** (`_post_signatures` → `POST /signatures`). Chữ ký khung hình video do `Libs/XFrameSign.py` lấy theo lô (`/framesign/batch`, 1 lô = 300 giây, xin lô mới khi còn 60 giây → khoảng 15 request/giờ cho mỗi luồng).

Gói RapidAPI có hạn mức request theo tháng. Đếm theo code hiện tại (chưa đo thực tế):

| Nguồn | Vị trí | Tần suất | Request/giờ |
|---|---|---|---|
| Heartbeat của agent (`webcast/room/ping/anchor/`) | `Libs/stream_agent.py:86` `HEARTBEAT_MS = 5_000`, `_send_heartbeat` `:362` → `Stream.anchorHeartbeat` `TiktokStreamKeyGenerator.py:1440` → `_pingAnchorStatus` `:1360` (ký 1 lần/heartbeat, `:1398`) | 5 s | ~720 |
| Kiểm tra vi phạm của agent | `stream_agent.py:88` `SAFETY_MS = 30_000`, `_poll_safety` `:578` → `getViolationStatus` `TiktokStreamKeyGenerator.py:1937` (2 request `getEcoViolationList`; cứ lần thứ 4 thêm `getCreateRoomInfo` + `getRoomInfo`) | 30 s | ~300 |
| Ký khung hình | `XFrameSign.py:49-50` | ~4 phút | ~15 |
| Panel: khán giả + vi phạm | `refresh_audience_safety` `TiktokStreamKeyGenerator.py:5166`, timer `:3288` 15 s (60 s khi không focus, `:232`, `:6039`); chạy **cả khi không live**, chỉ cần có cookies (`sync_audience_safety_timer` `:4847`) | 15 s / 60 s | ~960–1.200 (focus) / ~120 (không focus) |
| Panel: thống kê realtime | `sync_realtime_stats_timer` `:4737`, timer `:3284` 5 s, chỉ khi live + focus; `refresh_realtime_stats` `:4752` → `getRealtimeStats` (1 request) | 5 s | ~720 |

Mỗi `getXxx` ở trên gọi `_signed_get_json` đúng 1 lần (= 1 request RapidAPI).

**Ví dụ:** 1 account live 2 giờ/ngày, panel thu nhỏ ≈ 1.150 × 2 × 30 ≈ 69.000 request/tháng.

### 0.2 Kiến trúc liên quan (sau spec 001)
- Mỗi account đang live có **1 tiến trình agent** (`Libs/stream_agent.py`, class `StreamAgent`) giữ heartbeat, proxy, kiểm tra vi phạm, gửi Telegram. Panel (`StreamKeyGeneratorWindow`) chỉ hiển thị và gửi lệnh qua `AgentHub` (`Libs/agent_client.py`).
- Panel biết account đang chọn có live hay không qua `self.is_live` (cập nhật từ snapshot agent, `apply_agent_snapshot`). Agent gửi sự kiện `safety` (status + `active_violation_count`), panel lưu ở `self._agent_safety[account_id]` (`TiktokStreamKeyGenerator.py:6276`).
- **Panel và agent đang kiểm tra vi phạm trùng nhau** cho cùng account khi live: panel 15 s, agent 30 s.
- Thiết lập theo account nằm ở profile `accounts/<id>/config.json`; danh sách key: `Libs/accounts.py:23` `PROFILE_KEYS`. Agent đọc profile lúc `cmd_start` (`stream_agent.py:208` `self.store.load_profile(...)`). Panel ghi profile trong `save_config` (`TiktokStreamKeyGenerator.py:~6497`) và đọc trong `load_config` (`:~6606`), mẫu: `chat_notification_sound` / `chat_sound_checkbox` (`:3550`).
- Heartbeat bắt buộc giữ nhịp: ngừng thì TikTok tự đóng room (spec 001 mục 0). **Không đổi `HEARTBEAT_MS`.**

### 0.3 Cấu trúc chữ ký heartbeat (cơ sở cho thử nghiệm dùng lại)
Trong `_pingAnchorStatus` (`:1360-1438`):
- Query = `_studio_params` (`:705-736`): toàn giá trị cố định trong một buổi live (aid, device_id, install_id, version, màn hình, region). **Không có timestamp/nonce.**
- Body = `status`, `room_id`, `stream_id` → `x-ss-stub` = băm body. Chỉ đổi khi status đổi (live ↔ pause).
- Chữ ký lấy từ `_build_signature_headers(get_synced_unix_seconds(), aid, params, x_ss_stub)` (`:386`). Thứ duy nhất khác giữa hai heartbeat là **thời điểm ký** (`x-khronos`).
- Code hiện tại đã dùng lại cùng một bộ header cho lần gửi lại sau timeout trong cùng một lần ping (`:1419-1436`).
- Không có bằng chứng nào trong repo về việc TikTok chấp nhận `x-khronos` cũ tới bao lâu. README ghi chữ ký sai có thể dẫn tới hạn chế hiển thị LIVE ("integrity/authenticity violation").
- Android (`device_platform == 'android'`) ký ở chỗ khác (`_request_json` `:988`, `_build_signature_headers` trả `{}`), **không thuộc phạm vi thử nghiệm**.

## 1. Mục tiêu
1. Bỏ các request trùng lặp hoặc chỉ để hiển thị mà không mất tính năng an toàn.
2. Giãn nhịp kiểm tra vi phạm của agent.
3. Thêm **thử nghiệm** dùng lại chữ ký heartbeat, tắt mặc định, bật riêng từng account để Sir thử trên account phụ.
4. Ghi README: thao tác nào tốn RapidAPI, cách bật thử nghiệm, cách đo.

## 2. Quyết định

| # | Quyết định | Lý do | Phương án đã loại |
|---|---|---|---|
| D1 | Sir chốt: **có** đưa thử nghiệm dùng lại chữ ký heartbeat vào phương án (2026-11-27). | Heartbeat là nguồn tốn nhất (~720/h/account). | Không động heartbeat (Sir không chọn). |
| D2 | Thử nghiệm **tắt mặc định**, bật theo **từng account** (key profile `heartbeat_signature_reuse_seconds`, giá trị 0/30/60). | Rủi ro bị TikTok đánh dấu âm thầm; Sir cần thử trên account phụ trước, không ảnh hưởng account chính. | Key global (bật là ảnh hưởng mọi account); bật mặc định (rủi ro). |
| D3 | Chữ ký dùng lại bị **bỏ ngay** khi: heartbeat lỗi bất kỳ (exception hoặc webcast error), status đổi, hoặc quá tuổi tối đa. | Lỡ TikTok từ chối thì lần sau ký mới, không lặp lỗi. | Chỉ dựa vào tuổi (lỗi sẽ lặp tới khi hết hạn). |
| D4 | Không đổi `HEARTBEAT_MS` (5 s). | Đổi nhịp heartbeat có thể làm TikTok đóng room; dùng lại chữ ký giảm request mà không đổi nhịp. | Giãn heartbeat lên 10–15 s. |
| D5 | Agent kiểm tra vi phạm **60 s** (thay 30 s); chi tiết phòng vẫn mỗi 4 lần (= 4 phút). | Giảm ~300 → ~150/h. Cảnh báo Telegram chậm tối đa 60 s, chấp nhận được. *(Đề xuất của phiên Opus, Sir duyệt khi đọc spec.)* | 120 s (cảnh báo chậm 2 phút). |
| D6 | Panel **không gọi `getViolationStatus`** khi account đang chọn có agent live (`self.is_live`), trừ khi Sir bấm **Refresh Audience / Safety** (`force=True`). Vùng vi phạm hiển thị trạng thái agent gửi (`_agent_safety`) kèm ghi chú "Monitored by the background stream". | Agent đã kiểm tra và gửi Telegram; panel kiểm tra lại là trùng. *(Đề xuất, Sir duyệt.)* | Panel vẫn kiểm tra nhưng 60 s (vẫn trùng). |
| D7 | Khi **không live**: panel kiểm tra vi phạm **5 phút/lần khi focus**, **dừng khi không focus**. Nút Refresh vẫn chạy ngay. | Không live thì vi phạm chỉ để xem; không cần 15 s. *(Đề xuất, Sir duyệt.)* | Giữ 15 s / 60 s; tắt hẳn khi không live. |
| D8 | Thống kê realtime của panel: **15 s** (thay 5 s), vẫn chỉ khi live + focus. | Chỉ để hiển thị. ~720 → ~240/h. *(Đề xuất, Sir duyệt.)* | Giữ 5 s; 30 s. |
| D9 | Không đổi logic ký khung hình (`XFrameSign`). | Đã theo lô, chỉ ~15/h. | — |

## 3. Thiết kế

### 3.1 Agent: giãn kiểm tra vi phạm (D5)
- `Libs/stream_agent.py`: `SAFETY_MS = 60_000`. Không đổi `include_details = self._safety_ticks % 4 == 0`.

### 3.2 Panel: bỏ kiểm tra vi phạm trùng và giãn nhịp (D6, D7, D8)
Trong `TiktokStreamKeyGenerator.py`:
- Hằng mới cạnh `UNFOCUSED_VIOLATION_POLL_SECONDS` (`:232`):
  - `REALTIME_STATS_POLL_MS = 15_000`
  - `AUDIENCE_SAFETY_LIVE_POLL_MS = 15_000` (nhịp khi live + focus; chỉ còn gọi audience)
  - `IDLE_VIOLATION_POLL_MS = 300_000` (không live + focus)
- Thay mọi chỗ `setInterval(5000)` của `realtime_stats_timer` (`:3284`, `:6021`) bằng `REALTIME_STATS_POLL_MS`.
- `sync_audience_safety_timer` (`:4847`) quyết định chạy/dừng và interval:
  - không có cookies → dừng (như cũ);
  - live + focus → chạy `AUDIENCE_SAFETY_LIVE_POLL_MS`;
  - live + không focus → **dừng** (audience đã bị gate theo focus; vi phạm do agent lo);
  - không live + focus → chạy `IDLE_VIOLATION_POLL_MS`;
  - không live + không focus → dừng.
  `sync_polling_focus` (`:6010`) và `set_stream_state` gọi hàm này thay cho các `setInterval` rải rác; xóa `setInterval(UNFOCUSED_VIOLATION_POLL_SECONDS * 1000)` và hằng nếu không còn dùng.
- `refresh_audience_safety(force=False)` (`:5166`): tính `skip_safety = self.is_live and not force`. Worker chỉ gọi `getViolationStatus` khi `not skip_safety`; nếu skip, `safety = None`. Nếu `skip_safety` và không fetch audience → không tạo thread, return sớm (trả spinner/nút về trạng thái thường).
- `apply_audience_safety` (`:5239`): nếu `result["safety"] is None` → **giữ nguyên** các ô vi phạm chi tiết hiện có, cập nhật dòng trạng thái từ `self._agent_safety.get(self.account_id)` (status + số vi phạm active) và hiện ghi chú `Monitored by the background stream`. Không chạy phần phát hiện ID vi phạm mới (agent đã lo, tránh nháy taskbar trùng).
- Khi sự kiện agent `safety` tới cho account đang chọn (`:6276`), cập nhật dòng trạng thái đó luôn (không cần đợi timer).

### 3.3 Thử nghiệm dùng lại chữ ký heartbeat (D1–D4)
**Chỉ áp dụng heartbeat PC (LIVE Studio).** Android giữ nguyên.

1. `Libs/accounts.py`: thêm `"heartbeat_signature_reuse_seconds"` vào `PROFILE_KEYS`.
2. `TiktokStreamKeyGenerator.py`, cạnh `_build_signature_headers` (`:386`): cache cấp module, có lock (agent ký từ thread nền):
   ```python
   _HEARTBEAT_SIGNATURE_CACHE = {}   # key -> (created_monotonic, headers)
   _HEARTBEAT_SIGNATURE_LOCK = threading.Lock()
   HEARTBEAT_SIGNATURE_REUSE_CHOICES = (0, 30, 60)

   def heartbeat_signature_reuse_seconds(value):
       """Clamp a profile value to an allowed choice; anything else means off."""

   def _heartbeat_signature_headers(aid, params, x_ss_stub, reuse_seconds):
       # reuse_seconds <= 0 -> always _build_signature_headers (behaviour unchanged)
       # key = (aid, urlencode(sorted(params.items())), x_ss_stub)
       # hit and age < reuse_seconds -> return dict(cached) and log "reused age=Ns"
       # miss -> build with get_synced_unix_seconds(), store, return

   def invalidate_heartbeat_signature():
       """Drop every cached heartbeat signature (called after any heartbeat error)."""
   ```
   Header trả về dùng **nguyên bộ** từ lần ký (kể cả `x-khronos` gốc), không ghép timestamp mới.
3. `_pingAnchorStatus(..., signature_reuse_seconds=0)`: thay `_build_signature_headers(...)` ở `:1398` bằng `_heartbeat_signature_headers(params["aid"], params, x_ss_stub, signature_reuse_seconds)`. Các caller khác (prepare/pause/resume/end gọi `_pingAnchorStatus` với `repeat`) giữ mặc định 0 = ký mới như cũ.
4. `anchorHeartbeat(..., signature_reuse_seconds=0)` truyền xuống; bọc thân hàm: nếu `_pingAnchorStatus` hoặc `_raise_for_webcast_error` ném lỗi → `invalidate_heartbeat_signature()` rồi ném lại.
5. `Libs/stream_agent.py`: lúc `cmd_start` đọc `heartbeat_signature_reuse_seconds(profile.get("heartbeat_signature_reuse_seconds"))`, lưu vào ctx (hoặc thuộc tính agent); `_send_heartbeat` truyền `signature_reuse_seconds=` vào `stream.anchorHeartbeat`. Bất kỳ đường lỗi heartbeat nào trong `_on_heartbeat` đều gọi `invalidate_heartbeat_signature()` (phòng khi lỗi xảy ra ngoài `anchorHeartbeat`). Ghi log agent 1 dòng lúc start: `heartbeat signature reuse: off|30s|60s`.
6. Panel (Settings → trang có `chat_sound_checkbox`, `:3550`): thêm `QComboBox` "Heartbeat signature reuse (experimental)" với 3 mục `Off` / `30 s` / `60 s`, tooltip tiếng Anh: giảm request RapidAPI, có thể khiến TikTok đánh dấu tài khoản, chỉ thử trên account phụ, áp dụng từ lần Go Live sau. Lưu/đọc như `chat_notification_sound` (profile theo account).
7. Log để Sir đo: mỗi lần cache hit ghi `heartbeat signature reused age=<n>s` qua logger hiện có của `TiktokStreamKeyGenerator`/agent; không log giá trị header.

### 3.4 README
Thêm mục `## RapidAPI usage` (sau mục "RapidAPI Signing"): bảng nguồn request và nhịp mới (sau spec này), ví dụ ước tính/tháng, cách xem `logs/rapidapi_quota.json` và trong Settings, cách bật thử nghiệm (account phụ, Off/30/60, rủi ro, quay về Off nếu thấy vi phạm/heartbeat lỗi).

## 4. Ràng buộc
- Không đổi `HEARTBEAT_MS`, logic proxy, ký khung hình, luồng Go Live/Pause/End.
- Telegram vẫn chỉ do agent gửi (spec 001).
- Không log chữ ký, cookies, token (memory `BUG-001`).
- Test patch `gui.CONFIG_PATH`; không thêm đường dẫn dữ liệu tính lúc import.

## 5. Kiểm tra tay (Sir)
1. Trước khi đổi: ghi lại số request còn lại trong `logs/rapidapi_quota.json`, live 30 phút với panel thu nhỏ, ghi lại số mới → mức cũ.
2. Sau T1–T3: lặp lại → kỳ vọng giảm từ ~575 xuống ~440 request/30 phút cho 1 account (heartbeat chưa đổi).
3. Bật thử nghiệm 30 s trên **account phụ**, live vài buổi: theo dõi `agent_<id>.log` (dòng `reused`, không có lỗi heartbeat liên tiếp), live không bị TikTok đóng, danh sách vi phạm không có mục mới. Sạch thì thử 60 s.
4. Thấy lỗi heartbeat lặp, room bị đóng, hoặc vi phạm integrity → đặt về Off và báo lại.
