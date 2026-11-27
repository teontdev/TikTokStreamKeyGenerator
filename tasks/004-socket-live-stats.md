# Tasklist 004 — Stats từ websocket chat (mặc định), poll 15 s dự phòng

Spec: `specs/004-socket-live-stats.md`

Memory áp dụng: `BUG-002` (hoãn lời gọi trên cửa sổ bằng `single_shot(self, ...)` nếu cần defer). Theo tinh thần `BUG-001`: không log URL, cookie hay payload của socket. Chỉ được log dòng một lần theo spec D9.

## Quy ước
- Trạng thái: `[ ]` chưa làm · `[*]` đang làm · `[x]` xong.
- Commit:
  - Mỗi task 1 commit `004/T<n>: <mô tả>`.
  - Commit đầu tiên kèm spec và tasklist.
  - Chỉ stage file của task cùng tasklist.
  - Không stage `_telegram_secret.py`. Không dùng `git add -A`, `git add .` hay `git commit -a`.
- Test: `.venv\Scripts\python scripts\run_tests.py <module...>`.
- Người viết:
  - T1 khoảng 50 dòng trong 2 file → tự làm.
  - T2 hơn 50 dòng trong 4 file → theo `model-routing`: giao codex, kèm brief trích spec mục 3 (D3–D9) và 4.2. Codex hỏng thì giao `implementer-haiku`.
  - T3 tự làm.

## Tasks

- [x] **T1 — Giải mã RoomUserSeq/Like và callback `on_stats` trong `LiveChatClient`** (spec D2, mục 4.1)
  - Kết quả: `RoomStatsUpdate`, `ROOM_STATS_METHODS`, `on_stats` gộp mỗi batch. `test_live_chat` 37 OK. Reviewer (Sonnet): APPROVE. Áp 2 gợi ý: gọi `on_messages` trước `on_stats` để lỗi đường stats không làm mất chat, và thêm test field 3 kiểu bytes không sinh update.
  - Chỉ sửa: `Libs/live_chat.py`, `tests/test_live_chat.py`
  - Thêm `RoomStatsUpdate`. Mở rộng `decode_response` cho 4 tên method, đọc field 3 của payload. Field vắng thì là `None` và không append.
  - `LiveChatClient(..., on_stats=None)`. `_deliver` tách stats trước bước lọc trùng, bỏ update khác phòng, gộp giá trị cuối khác `None`, gọi `on_stats` đúng 1 lần mỗi batch.
  - Test viết trước, phải fail trước khi sửa code. Dùng helper `integer`/`binary`/`text`/`response` sẵn có:
    1. `WebcastRoomUserSeqMessage` có field 3 = 120 → `viewer_count=120`. `RoomUserSeqMessage` cũng nhận.
    2. `WebcastLikeMessage` có field 3 = 5000 → `total_likes=5000`. Không có field 3 → không có update.
    3. Batch gồm comment, Like(10), Like(20) và RoomUserSeq(7): `on_stats` được gọi 1 lần với `(7, 20)`, và `on_messages` vẫn nhận comment.
    4. Update có `room_id` khác `client.room_id` bị bỏ.
    5. `on_stats=None` thì không lỗi.
    6. Sửa `test_unknown_and_bad_messages_do_not_hide_valid_comments` (`:102-106`): Like hỏng (`b'\xff'`) vẫn không che comment.
  - Verification: `run_tests.py test_live_chat`
  - Review: `reviewer` Sonnet. Input là protobuf từ mạng, nhưng chỉ đọc số nguyên trong `try/except` sẵn có.

- [x] **T2 — Combo nguồn Stats; chế độ socket mặc định, không poll; poll 15 s dự phòng** (spec D3–D9, mục 4.2) · Depends: T1
  - Kết quả:
    - Người viết: subagent Sonnet. Codex đã bị dừng theo yêu cầu của Sir vì chạy lâu.
    - Verification pass, 120 test.
    - Lệch brief có chủ đích:
      - dùng `save_config(show_message=False)` để không bật popup "Settings saved";
      - không reset thêm trong nhánh identity của `sync_chat`, vì `stop_chat` đã reset.
    - Reviewer (Sonnet): APPROVE. Reviewer đã lần theo luồng đổi account giữa account socket và account poll; `set_stream_state` đồng bộ lại timer, đúng.
  - Gợi ý chưa làm (chấp nhận): một lượt poll đang bay lúc chuyển poll → socket có thể ghi số poll một lần, và update socket kế tiếp sẽ sửa lại.
  - Chỉ sửa: `Libs/accounts.py`, `TiktokStreamKeyGenerator.py`, `tests/test_accounts.py`, `tests/test_gui_responsiveness.py`
  - Làm đúng các bước 1–10 ở spec mục 4.2:
    - profile key `stats_source` và hàm chuẩn hoá;
    - combo **Source** ở hàng 3, cột 2–3 của card Stats;
    - lưu và nạp config;
    - signal `chat_stats_received`, `on_chat_stats` và `_socket_stats`;
    - `_stats_from_socket`;
    - gate trong `sync_realtime_stats_timer` và `refresh_realtime_stats`;
    - xoá state trong `stop_chat` và khi đổi identity;
    - `on_stats_source_changed` và placeholder `—`.
  - Test viết trước, phải fail trước khi sửa code. Danh sách test theo spec mục 5:
    - `test_accounts`: chuẩn hoá `stats_source`, lưu và nạp profile.
    - `test_gui_responsiveness`: mục 1–6.
    - Mục 7: các test cũ đang khẳng định timer stats chạy phải chọn `poll` trước, giữ nguyên ý nghĩa.
  - Verification: `run_tests.py test_gui_responsiveness test_live_chat test_accounts test_account_binding test_panel_agent`
  - Review: `reviewer` Sonnet (mặc định Opus nếu diff do codex viết dài hơn 150 dòng). Đây là thay đổi hiển thị và nhịp poll, không đụng tiền, auth hay secret.

- [*] **T3 — README và smoke trên LIVE thật** (spec mục 2, 6) · Depends: T1, T2
  - README: đã xong. Reviewer (Sonnet) APPROVE; đã áp gợi ý ghi "at least 1 request per attempt", vì bootstrap có thể thử nhiều URL. **Còn chờ smoke trên LIVE thật** (bước 1–5 bên dưới), nên task giữ `[*]`.
  - Chỉ sửa: `README.md` (và tasklist để ghi evidence)
  - README, mục `## RapidAPI usage`:
    - Dòng Stats ghi: "Live socket (default): no requests, live viewers and likes only; Poll every 15 s (backup): ~480 / hour while the Stats tab is open".
    - Thêm một câu: nếu socket rớt thì app tự kết nối lại (1 request mỗi lần), và **Refresh Stats** lấy đủ số một lần (2 request).
  - Smoke (Sir chạy, cần một LIVE thật; build bản mới trước):
    1. Mở LIVE, console hoặc log có dòng `Live socket stats active` kèm số.
    2. Tab Stats ở chế độ Live socket: Live Viewers khớp (hoặc gần khớp) với app TikTok hoặc với **Refresh Stats**.
    3. Để tab Stats mở 3 phút: RapidAPI quota không giảm vì Stats.
    4. Tắt mạng khoảng 10 giây rồi bật lại: tab Chat hiện `Reconnecting…` rồi kết nối lại, Live Viewers tiếp tục nhảy.
    5. Nếu Live Viewers trống hoặc sai thì ghi vào tasklist, chuyển combo sang Poll, và báo lại để chỉnh field (spec mục 6).
  - Task chờ evidence: commit README với task giữ `[*]`. Khi có kết quả smoke, ghi evidence theo quy tắc `/implement` mục 2.8.
  - Verification: đọc lại README, đối chiếu với spec D4–D6 và kết quả smoke.
