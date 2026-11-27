# Tasklist 002 — Giảm số request RapidAPI

Spec: `specs/002-reduce-rapidapi-usage.md` (đọc mục 0, 2, 3 trước khi làm task bất kỳ)

Memory áp dụng: `BUG-001` (không log exception/URL/header có chứa secret; ở đây: không log chữ ký heartbeat).

## Quy ước
- Trạng thái: `[ ]` chưa làm · `[*]` đang làm · `[x]` xong.
- Commit: mỗi task 1 commit `002/T<n>: <mô tả>`, chỉ stage file của task + tasklist này. Commit đầu tiên kèm spec + tasklist.
- Test: `.venv\Scripts\python scripts\run_tests.py <module...>`.
- Không stage `_telegram_secret.py`. Không dùng `git add -A` / `git add .` / `git commit -a`.
- Người viết: T1, T3, T5 ≤ 50 dòng → tự làm. T2, T4 có thể > 50 dòng → theo `model-routing`.

## Tasks

- [x] **T1 — Agent kiểm tra vi phạm 60 s** (spec 3.1, D5)
  - Kết quả: `SAFETY_MS = 60_000`, test `test_violation_monitor_polls_every_minute`; `test_stream_agent` + `test_telegram_notify` pass. Reviewer (Sonnet): không finding; lưu ý cảnh báo "restricted" (cần `create_info`) trễ tới 4 phút thay vì 2 phút — đúng D5.
  - Chỉ sửa: `Libs/stream_agent.py`, `tests/test_stream_agent.py`
  - `SAFETY_MS = 60_000`. Giữ `include_details` mỗi 4 lần.
  - Test: khẳng định `StreamAgent.SAFETY_MS == 60_000` và timer `safety` dùng giá trị đó (theo cách test hiện có tạo agent trong `test_stream_agent.py`).
  - Verification: `run_tests.py test_stream_agent test_telegram_notify`

- [x] **T2 — Panel bỏ kiểm tra vi phạm trùng, giãn nhịp** (spec 3.2, D6–D8)
  - Kết quả: 3 hằng nhịp mới; live không gọi `getViolationStatus` (trừ Refresh tay), dòng trạng thái lấy từ agent. Verification + full suite pass. Reviewer (Sonnet) 2 Important đã sửa: panel trống chi tiết tới 5 phút (đổi account/hết live/khởi động/alt-tab reset timer) → `_safety_fetched_at` + `single_shot` tải ngay khi chưa có chi tiết hoặc chi tiết idle đã cũ (live tải 1 lần `force=True`); kèm guard `is_live` trước `_show_agent_safety`. Re-review: 1 Important (lần tải bị bỏ khi đang in-flight) → kết quả `safety=None` gọi lại `sync_audience_safety_timer` (không gọi ở nhánh lỗi để tránh lặp). Còn tồn (chấp nhận): Refresh tay lúc live có thể bật popup cho vi phạm agent đã báo Telegram.
  - Chỉ sửa: `TiktokStreamKeyGenerator.py`, `tests/test_gui_responsiveness.py` (hoặc `tests/test_panel_agent.py` nếu test panel/agent nằm ở đó)
  - Thêm hằng `REALTIME_STATS_POLL_MS`, `AUDIENCE_SAFETY_LIVE_POLL_MS`, `IDLE_VIOLATION_POLL_MS`; gom quyết định interval/chạy-dừng vào `sync_audience_safety_timer` theo bảng 5 trường hợp ở spec 3.2; `sync_polling_focus`/`set_stream_state` chỉ gọi hàm đó.
  - `refresh_audience_safety`: `skip_safety = self.is_live and not force`; skip + không fetch audience → return sớm, không tạo thread.
  - `apply_audience_safety`: `safety is None` → giữ ô chi tiết, cập nhật dòng trạng thái từ `self._agent_safety`, ghi chú `Monitored by the background stream`, không chạy phát hiện ID mới.
  - Sự kiện agent `safety` cho account đang chọn cập nhật dòng trạng thái ngay.
  - Test (fail trước, pass sau):
    1. live + focus: `refresh_audience_safety()` không gọi `getViolationStatus`; `force=True` thì có gọi.
    2. không live + focus: timer chạy với `IDLE_VIOLATION_POLL_MS`; không focus: timer dừng (cả live và không live).
    3. live + focus: `realtime_stats_timer.interval() == REALTIME_STATS_POLL_MS`.
    4. `apply_audience_safety({"safety": None, ...})` không xóa danh sách vi phạm đang hiển thị.
  - Sửa các test cũ đang khẳng định 5000/15000/60000 cho phù hợp nhịp mới (grep `setInterval\|interval()` trong `tests/`).
  - Verification: `run_tests.py test_gui_responsiveness test_panel_agent test_live_chat test_region_context`

- [x] **T3 — Profile key + lựa chọn trong Settings** (spec 3.3 bước 1, 6)
  - Kết quả: key trong `PROFILE_KEYS`; `HEARTBEAT_SIGNATURE_REUSE_CHOICES` + `heartbeat_signature_reuse_seconds()` đặt ở `Libs/accounts.py` (lệch spec có chủ ý: agent T4 cũng import, tránh agent import module GUI). ComboBox hàng 7 của options grid (sau dòng gợi ý, không chen giữa các hàng có sẵn). Verification pass. Reviewer (Sonnet): APPROVE, không finding.
  - Chỉ sửa: `Libs/accounts.py`, `TiktokStreamKeyGenerator.py`, `tests/test_accounts.py`
  - Thêm `heartbeat_signature_reuse_seconds` vào `PROFILE_KEYS`. ComboBox `Off / 30 s / 60 s` cạnh `chat_sound_checkbox`; lưu int 0/30/60 trong `save_config`, đọc trong `load_config` (giá trị lạ → Off).
  - Test: profile round-trip giữ key; giá trị lạ (vd. 45, "abc") đọc ra Off.
  - Verification: `run_tests.py test_accounts test_account_binding test_client_modes`

- [x] **T4 — Dùng lại chữ ký heartbeat (thử nghiệm)** (spec 3.3 bước 2–5, 7) · Depends: T3
  - Kết quả: cache chỉ giữ chữ ký mới nhất; Android bỏ qua (2 lớp: hàm + agent đặt 0 khi không phải PC); `AgentDeps.invalidate_heartbeat_signature` (mặc định no-op). Test đặt trong `test_region_context` (cache) và `test_stream_agent` (agent), không tạo file mới. Verification + full suite pass. Reviewer (Opus): APPROVE, không finding. Không áp gợi ý giảm log: spec yêu cầu log mỗi lần hit (~600 dòng/giờ khi 30 s) để Sir đo.
  - Chỉ sửa: `TiktokStreamKeyGenerator.py`, `Libs/stream_agent.py`, `tests/test_stream_agent.py`, `tests/test_region_context.py` (hoặc file test mới `tests/test_heartbeat_signature.py`)
  - Cache module-level + lock: `heartbeat_signature_reuse_seconds()`, `_heartbeat_signature_headers()`, `invalidate_heartbeat_signature()` theo spec 3.3 bước 2. Trả nguyên bộ header (kể cả `x-khronos` gốc).
  - `_pingAnchorStatus(signature_reuse_seconds=0)` và `anchorHeartbeat(signature_reuse_seconds=0)`; lỗi trong `anchorHeartbeat` → invalidate rồi ném lại. Caller khác giữ 0.
  - Agent: đọc key từ profile lúc `cmd_start`, truyền vào `anchorHeartbeat`; lỗi trong `_on_heartbeat` → invalidate; log 1 dòng chế độ lúc start. Không log giá trị header.
  - Test (patch `signature_headers`/`_post_signatures` đếm số lần gọi):
    1. reuse=0: 3 heartbeat → 3 lần ký.
    2. reuse=30: 3 heartbeat trong 30 s → 1 lần ký, header giống hệt nhau; sau khi thời gian (patch `time.monotonic`) vượt 30 s → ký mới.
    3. status đổi (live → pause) → ký mới.
    4. heartbeat ném lỗi → lần sau ký mới.
    5. Android params (`device_platform=android`) → không cache, hành vi như cũ.
    6. Agent truyền đúng giá trị từ profile (0 khi thiếu key).
  - Verification: `run_tests.py test_stream_agent test_region_context test_gui_responsiveness` (+ file test mới nếu có)
  - Review: reviewer mức Opus (đụng chữ ký request gửi TikTok).

- [x] **T5 — README: mục RapidAPI usage** (spec 3.4) · Depends: T1, T2, T4
  - Kết quả: bảng 5 nguồn, ví dụ 2 h/ngày × 30 ngày (~53.000 / ~17.000 / ~13.500), quota, thử nghiệm và rủi ro. Reviewer (Sonnet) đối chiếu code: APPROVE; đã sửa 1 Important (thiếu số panel ~720/giờ khi focus) và các gợi ý (tên trang Settings → Stream/Account, 13.500, ~3 request/lần check idle).
  - Chỉ sửa: `README.md`
  - Mục `## RapidAPI usage` sau "RapidAPI Signing": bảng nguồn request với nhịp mới, ví dụ ước tính/tháng, cách xem quota, cách bật thử nghiệm và rủi ro (tiếng Anh, theo giọng README).
  - Verification: đọc lại; số trong bảng khớp hằng trong code sau T1–T4.
