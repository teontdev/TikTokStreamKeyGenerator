# Tasklist 003 — Giảm request RapidAPI của panel

Spec: `specs/003-reduce-panel-requests.md` (phần A: mục 1–5; phần B: mục 6–9)

Memory áp dụng: `BUG-002` (hoãn lời gọi trên cửa sổ bằng `single_shot(self, ...)`).

## Quy ước
- Trạng thái: `[ ]` chưa làm · `[*]` đang làm · `[x]` xong.
- Commit: mỗi task 1 commit `003/T<n>: <mô tả>`; commit đầu tiên kèm spec và tasklist. Chỉ stage file của task cùng tasklist.
- Test: `.venv\Scripts\python scripts\run_tests.py <module...>`.
- Không stage `_telegram_secret.py`. Không dùng `git add -A` / `git add .` / `git commit -a`.
- Người viết: T1, T2 mỗi task ước tính khoảng 50 dòng trong 2 file → tự làm; nếu vượt 50 dòng thì theo `model-routing`. T3 tự làm.

## Tasks

- [x] **T1 — Gate poll stats/audience theo tab đang mở** (spec D1–D7, mục 3)
  - Kết quả: `_workspace_view_shown`, timer/refresh gate theo tab, `show_workspace_view` sync + refresh tab mới. Verification pass. Reviewer (Sonnet) 1 Important đã sửa: khi live mà không ở tab Audience, lượt kiểm vi phạm (force) mất `room_id` → trạng thái thiếu room info; giờ chỉ xoá `room_id` khi không live. Áp gợi ý: mở tab Audience lúc chưa có chi tiết thì không gọi refresh trùng. Re-review: APPROVE. Traceback MagicMock trong `test_go_live_room_check_runs_in_worker` có sẵn ở baseline (lượt kiểm idle chạy khác thời điểm so với patch của test), test vẫn pass.
  - Chỉ sửa: `TiktokStreamKeyGenerator.py`, `tests/test_gui_responsiveness.py`
  - Thêm `_workspace_view_shown(key)`. Sửa `sync_realtime_stats_timer`, `refresh_realtime_stats`, `refresh_audience_safety` (`can_fetch_audience` và `bottom_notice`), `sync_audience_safety_timer` và `show_workspace_view` đúng spec mục 3.
  - Test viết trước và phải fail trước khi sửa code. Mở tab bằng `w.show_workspace_view(key)`; nếu việc này ghi `config.json` thật ngoài thư mục tạm của test thì patch `w.save_config`.
    1. Live, focus, đang ở tab `live`:
       - timer stats và timer audience đều dừng;
       - `refresh_realtime_stats()` không tạo thread;
       - `refresh_audience_safety()` không gọi `getOnlineAudience`.
    2. Live, focus, chuyển sang tab `stats`:
       - timer stats chạy với `REALTIME_STATS_POLL_MS`;
       - `refresh_realtime_stats` được gọi ngay 1 lần;
       - chuyển lại `live` thì timer stats dừng.
    3. Live, focus, chuyển sang tab `audience`: timer audience chạy với `AUDIENCE_SAFETY_LIVE_POLL_MS` và `getOnlineAudience` được gọi.
    4. Không live, focus, đang ở tab `live`: timer audience vẫn chạy với `IDLE_VIOLATION_POLL_MS` (D3).
    5. Live, `_safety_fetched_at=None`:
       - ở tab `live` thì không có lần tải `force=True`;
       - mở tab `safety` thì có đúng 1 lần (D4).
    6. `refresh_realtime_stats(force=True)` vẫn chạy khi không ở tab stats.
  - Sửa các test cũ đang giả định timer chạy khi live mà không mở tab: mở tab tương ứng trước, giữ nguyên ý nghĩa test. Các test đó là:
    - `test_live_panel_leaves_violation_checks_to_the_agent`
    - `test_poll_cadence_follows_focus_and_live_state`
    - `test_empty_or_stale_safety_details_fetch_immediately`
    - `test_stats_success_and_failure_restore_mode_control_after_end`
  - Verification: `run_tests.py test_gui_responsiveness test_panel_agent test_live_chat test_region_context`
  - Review: `reviewer` Sonnet (diff cơ học, chỉ GUI).

- [x] **T2 — Cache thông tin account và chi tiết vi phạm khi đổi account** (spec D8–D11, mục 9) · Depends: T1 (cùng file và cùng test file; làm sau để tránh xung đột)
  - Kết quả: `ACCOUNT_INFO_CACHE_SECONDS = 600`, `_account_info_cache` / `_safety_cache`, `_apply_safety_details(alert=)`, `_restore_cached_safety`; test đặt ở `test_account_binding`. Verification pass. Reviewer (Sonnet) 2 Important đã sửa:
    - Rời account đang live xoá mất phần vi phạm vừa khôi phục và tải lại. Đã sửa: khôi phục sau `apply_agent_snapshot`, và lần tải hoãn được kiểm lại bằng `_safety_fetch_due()` lúc chạy.
    - Vào account đang live thì hiện trạng thái cache thay vì của agent. Đã sửa: gọi `_show_agent_safety()` sau khi khôi phục.
  - Thêm (theo câu hỏi của reviewer): khi account đổi trạng thái agent, xoá luôn cache vi phạm. Re-review: APPROVE.
  - Còn tồn (chấp nhận): response account info đang bay có thể ghi lại cache sau khi entry vừa bị xoá vì agent đổi trạng thái (xác suất thấp).
  - Chỉ sửa: `TiktokStreamKeyGenerator.py`, `tests/test_gui_responsiveness.py` (hoặc `tests/test_account_binding.py` nếu test đổi account đang nằm ở đó; grep `switch_account` trong `tests/`)
  - Làm đúng các bước 1–9 ở spec mục 9.
  - Test viết trước và phải fail trước khi sửa code. Patch `Stream`/`getAccountInfo` hoặc `refresh_account_info` để đếm số lần gọi; patch `time.monotonic` để giả lập thời gian.
    1. A → B → A trong vòng 10 phút: chỉ lần vào A đầu tiên và lần vào B đầu tiên gọi `getAccountInfo`. Lần quay lại A dùng cache, và giao diện (tên, trạng thái, `can_go_live`) giống lần đầu.
    2. Quay lại A sau hơn 600 s thì tải mới.
    3. Đổi `device_type` hoặc file cookies thì không trúng cache cũ.
    4. `on_agent_state_changed(A, ...)` xoá cache của A, nên lần vào A kế tiếp tải mới.
    5. Lỗi tải (`handle_account_info_error`) xoá entry; nút Refresh luôn tải mới.
    6. Vi phạm: A có `safety` tải dưới 5 phút trước. Đổi B → A thì:
       - ô vi phạm hiện lại;
       - `_safety_fetched_at` bằng thời điểm gốc;
       - không có lần tải vi phạm ngay;
       - không emit `new_violation_detected`.
       Nếu bản lưu đã quá 5 phút thì có tải ngay như spec 002.
  - Verification: `run_tests.py test_gui_responsiveness test_account_binding test_accounts test_panel_agent`
  - Review: `reviewer` Sonnet. Đây là cache trạng thái hiển thị, không đụng tiền, auth hay secret.

- [x] **T3 — README cập nhật mục RapidAPI usage** (spec mục 4 và mục 9) · Depends: T1, T2
  - Kết quả: tách dòng Stats (~480/giờ) / Audience (~240/giờ) theo tab, thêm dòng "Switching accounts" và đoạn cache. Số liệu đã đối chiếu với các hằng. Reviewer (Sonnet): APPROVE; áp 2 gợi ý câu chữ (account đang LIVE ~6 request khi đổi; một lần kiểm đầy đủ khi lần đầu mở tab Audience/Safety lúc LIVE).
  - Chỉ sửa: `README.md`
  - Tách dòng panel thành hai dòng: Stats (khoảng 480/giờ, chỉ khi mở tab Stats) và Audience (khoảng 240/giờ, chỉ khi mở tab Audience). Thêm câu "LIVE/Chat tab costs no panel requests while live".
  - Thêm dòng "Switching accounts":
    - khoảng 9 request khi tải mới;
    - account đã xem trong 10 phút dùng lại thông tin, chi tiết vi phạm dùng lại trong 5 phút;
    - **Refresh Account Info** luôn tải mới.
  - Ví dụ ước tính tháng giữ nguyên.
  - Verification: đọc lại README, đối chiếu số liệu với các hằng `REALTIME_STATS_POLL_MS`, `AUDIENCE_SAFETY_LIVE_POLL_MS`, `ACCOUNT_INFO_CACHE_SECONDS`, `IDLE_VIOLATION_POLL_MS` và với số endpoint mỗi lượt.
