# Spec 004 — Stats lấy từ websocket chat (mặc định), poll 15 s chỉ là phương án dự phòng

Trạng thái: chốt với Sir ngày 2026-11-27, đã sửa theo góp ý vòng 2. Tiếp nối spec 003 (`specs/003-reduce-panel-requests.md`).

## 0. Vấn đề (hệ quả nghiệp vụ)

Khi Sir đang LIVE và mở tab **Stats**, panel tốn 2 request RapidAPI mỗi 15 giây, tức khoảng **480 request/giờ**:
- `getRealtimeStats`: tổng lượt xem, lượt thích, bình luận, share, fan mới;
- `getTrendsStats`: số người đang xem.

Con số Sir thực sự cần là **số người đang xem hiện tại**, còn lượt thích là phụ. TikTok đã tự đẩy hai số này qua websocket chat mà app đang mở sẵn, nhưng app vứt bỏ chúng.

Mục tiêu:
- Mặc định tab Stats lấy số từ websocket, **0 request poll**.
- Socket rớt thì tự kết nối lại (mỗi lần tốn 1 request ký), **không tự chuyển sang poll**.
- Poll 15 giây vẫn còn, nhưng chỉ là lựa chọn dự phòng Sir tự bật.

## 1. Hiện trạng code (đã quét)

- **Websocket chat** `LiveChatClient` (`Libs/live_chat.py:269`):
  - Chỉ ký 1 request lúc bootstrap `/webcast/im/fetch/` (`:351`). Sau đó nhận gói qua websocket, không ký thêm (`:395-426`).
  - **Đã có sẵn cơ chế tự kết nối lại:** khi lỗi, vòng `_run` chờ theo `retry_delays=(1, 2, 4, 8, 15, 30)` giây rồi bootstrap lại (`:427-439`).
  - Bộ đếm lỗi reset sau khi một kết nối sống được 30 giây (`:433-434`).
  - Mỗi lần kết nối lại tốn đúng 1 request ký. Trường hợp xấu nhất (lỗi liên tục) là mỗi 30 giây một lần, khoảng 120 request/giờ, vẫn thấp hơn 480.
- **Bộ giải mã** `decode_response` (`Libs/live_chat.py:166`):
  - Envelope gồm field 1 = tên loại message, field 2 = payload, field 3 = message id.
  - Bỏ qua mọi loại khác `ChatMessage`/`GiftMessage` (`:173`).
  - `common` nằm ở field 1 của payload. `common` field 3 là `room_id`, field 4 là timestamp (`:176`, `:186`).
  - `_integer()` trả về 0 khi field vắng mặt (`:78-80`), nên không phân biệt được "vắng" với "0".
- `_deliver` (`Libs/live_chat.py:313`) lọc message khác phòng (`:320`), lọc trùng theo `message_id` (`:327-332`), rồi gọi `on_messages(fresh)`.
- **Vòng đời socket trong GUI:**
  - `sync_chat` (`TiktokStreamKeyGenerator.py:6191`) mở client khi `is_live and current_room_id`, và dừng khi hết live.
  - Được gọi từ `set_stream_state` (`:6177`), đổi account (`:5869`)…
  - **Không phụ thuộc tab và focus.** Khi LIVE, socket luôn chạy, nên dùng nó cho stats không tốn thêm request.
- **Signal GUI:**
  - `chat_messages_received = Signal(object)` (`:3253`) được nối `on_chat_messages` (`:3363`).
  - Callback từ thread nền được gói `(generation, value)` để bỏ kết quả của client cũ (`:6215-6223`).
- **Poll stats:**
  - Timer `realtime_stats_timer` (`:3319`) dùng nhịp `REALTIME_STATS_POLL_MS = 15_000` (`:235`).
  - `sync_realtime_stats_timer` (`:4803`) chỉ chạy khi focus, live, có room và tab `stats` đang mở (spec 003).
  - `refresh_realtime_stats` (`:4819`) gọi `getRealtimeStats` (`:4866`) và `getTrendsStats` (`:4873`).
  - Nút **Refresh Stats** gọi `refresh_realtime_stats(force=True)` (`:4040`).
- **Card "Realtime Stats"** (`:3987-4046`):
  - Các ô `QLineEdit` read-only, trải trên các hàng 0–3, cột 0–3:
    - hàng 0: Live, Live Viewers;
    - hàng 1: Views, Likes;
    - hàng 2: Comments, Shares;
    - hàng 3: New Fans ở cột 0–1, cột 2–3 **đang trống**.
  - Nút Refresh ở hàng 4.
  - `apply_realtime_stats` (`:4894`) ghi các ô này. Không logic nghiệp vụ nào đọc lại.
- **Cài đặt theo account:**
  - Profile key khai báo ở `Libs/accounts.py:23-29` (`PROFILE_KEYS`).
  - Mẫu có sẵn: `heartbeat_signature_reuse_seconds`, có hàm chuẩn hoá `Libs/accounts.py:33-35` (giá trị lạ thì về mặc định).
  - Lưu qua dict profile trong `save_config` (`TiktokStreamKeyGenerator.py:6636`). Nạp lại trong `load_config` (`:6746-6747`).
- **Test hiện có:**
  - `tests/test_live_chat.py` có helper dựng protobuf (`integer`, `binary`, `text`, `comment`, `gift`, `response`, `push` ở `:19-60`).
  - `:102-106` khẳng định `WebcastLikeMessage` bị bỏ qua mà không che comment.
  - `tests/test_gui_responsiveness.py:200`, `:248` khẳng định nhịp timer stats bằng `REALTIME_STATS_POLL_MS` (đang ở chế độ poll).
  - `tests/test_accounts.py:184-197` kiểm profile key `heartbeat_signature_reuse_seconds`.

## 2. Nghiên cứu bên ngoài (tóm tắt, ngày 2026-11-27)

- Thư viện TikTokLive (isaackogan) dùng **cùng loại kết nối Webcast IM** này, nhưng vào phòng như người xem ẩn danh. Request bootstrap được ký qua Euler Stream.
  - Euler có gói free 1.500 request/ngày, gói trả phí từ $50/tháng.
  - Giấy phép là AGPL sửa đổi. Dùng thương mại hoặc closed-source phải công khai mã nguồn (theo bản tóm tắt trang LICENSE).
- Docs TikTokLive: `RoomUserSeqEvent.total` là số người đang xem, được đẩy "định kỳ". `LikeEvent.total` là tổng lượt thích.
- Số thứ tự field, theo schema zerodytrash và khớp tên field schema v3:
  - `WebcastRoomUserSeqMessage`: `common = 1`, `ranks = 2`, **`total` (số người đang xem) = 3**.
  - `WebcastLikeMessage`: `common = 1`, `count = 2`, **`total` (tổng lượt thích) = 3**, `user = 5`.
  - **Chưa kiểm chứng trên phòng thật của app.** Task T3 phải xác nhận.
- Socket **không có** số tổng cho lượt xem tích luỹ, bình luận, share và fan mới. `SocialMessage` chỉ báo từng sự kiện lẻ.

## 3. Quyết định đã chốt

- **D1 — Không tích hợp TikTokLive/Euler.** Mở rộng `LiveChatClient` sẵn có. Lý do:
  - không thêm nhà cung cấp ký thứ hai;
  - không mở socket thứ hai;
  - không dính AGPL;
  - socket hiện tại đã vào phòng bằng cookie và thiết bị của account.
- **D2 — Socket cung cấp hai số:**
  - số người đang xem, từ `WebcastRoomUserSeqMessage` field 3 (**số chính, ưu tiên**);
  - tổng lượt thích, từ `WebcastLikeMessage` field 3 (phụ).
  - Chấp nhận cả tên có và không có tiền tố `Webcast`.
  - Field vắng mặt thì là `None`, không phải 0.
- **D3 — Thêm lựa chọn nguồn Stats, lưu theo account (profile key `stats_source`):**
  - `"socket"`: **mặc định**. Giá trị thiếu hoặc lạ đều hiểu là `socket`.
  - `"poll"`: dự phòng, hành vi y như spec 003.
  - Lý do lưu theo account: đi theo đúng mẫu `heartbeat_signature_reuse_seconds` đã có sẵn đường lưu và nạp. Không phải tạo đường lưu mới cho cài đặt global.
- **D4 — Chế độ `socket`:**
  - **Không chạy timer poll stats, không có lượt poll tự động nào.** `sync_realtime_stats_timer` luôn dừng timer. `refresh_realtime_stats` không-force thì return ngay.
  - Ô **Live Viewers** và **Likes** cập nhật ngay khi socket đẩy số, ở mọi tab, không phụ thuộc focus. Việc này không tốn request.
  - Ô **Live** hiện "Live" khi đang live (lấy từ `is_live`, không cần request).
  - Các ô socket không có (**Views, Comments, Shares, New Fans**) để trống, placeholder `—`. Sir đã chấp nhận để trống.
  - Chưa nhận được số từ socket thì Live Viewers và Likes cũng để trống.
  - Nút **Refresh Stats** vẫn bấm được: lấy một lần đầy đủ (2 request) và ghi mọi ô. Sau đó socket tiếp tục ghi đè Live Viewers và Likes. Đây là thao tác chủ động của Sir, không tự động.
- **D5 — Socket rớt thì tự kết nối lại, không tự chuyển sang poll.**
  - Dùng cơ chế retry sẵn có của `LiveChatClient` (mục 1). Không thêm logic mới.
  - Trong lúc mất kết nối, các ô giữ số cuối cùng. Trạng thái kết nối đã hiện ở dòng trạng thái tab Chat (`Reconnecting in Ns · …`). Ngoài ra card Stats có một dòng trạng thái nhỏ (mục 4.2 bước 6).
- **D6 — Chế độ `poll`:** giữ nguyên spec 003 (15 s, 2 endpoint, chỉ khi focus và đang ở tab Stats). Socket stats bị bỏ qua, không ghi ô. Cách này để hai nguồn không giành nhau ghi cùng một ô.
- **D7 — Đổi nguồn ngay trong card Stats.**
  - Thêm combo **Source** ở hàng 3, cột 2–3 (đang trống), gồm hai mục: `Live socket` (data `socket`) và `Poll every 15 s` (data `poll`).
  - Khi đổi nguồn:
    - lưu config;
    - xoá các ô số;
    - gọi `sync_realtime_stats_timer()`;
    - nếu đổi sang `poll` mà đang live và đang ở tab Stats thì `refresh_realtime_stats()` ngay;
    - nếu đổi sang `socket` thì ghi lại số socket gần nhất của phòng hiện tại (nếu có).
- **D8 — Xoá số socket khi đổi phòng hoặc dừng chat** (đổi room, hết live, đổi account), để không hiện số của phòng trước.
- **D9 — Log tối thiểu.**
  - Mỗi kết nối chỉ in **một dòng** khi nhận giá trị stats đầu tiên: `Live socket stats active`, kèm số người xem và lượt thích.
  - Không log URL, cookie hay payload (theo `Libs/live_chat.py:430-431`).

Phương án đã loại:
- **Dùng TikTokLive + Euler:** thêm chi phí, thêm socket người xem, giấy phép AGPL (D1). Loại.
- **Tự quay về poll 15 s khi socket không có số trong 90 giây** (bản nháp đầu): Sir từ chối, vì socket rớt thì kết nối lại rẻ hơn poll. Loại.
- **Poll thưa 60 s song song với socket để lấy các ô phụ** (bản nháp đầu): Sir chỉ cần người xem hiện tại, các ô phụ để trống là được. Loại để đạt 0 request poll.
- **Đếm `SocialMessage`/`ChatMessage` để suy ra share, follow, bình luận:** chỉ đếm được từ lúc kết nối, sai lệch sau reconnect. Loại.
- **Cài đặt global thay vì theo account:** cần đường lưu mới trong `GLOBAL_KEYS`/`ui`. Theo account đã có mẫu sẵn. Loại.

## 4. Thiết kế

### 4.1 `Libs/live_chat.py`

1. Thêm dataclass:
   ```python
   @dataclass(frozen=True)
   class RoomStatsUpdate:
       room_id: str
       viewer_count: Optional[int] = None   # WebcastRoomUserSeqMessage field 3
       total_likes: Optional[int] = None    # WebcastLikeMessage field 3
   ```
2. `decode_response`:
   - Thêm 4 tên method: `RoomUserSeqMessage`, `WebcastRoomUserSeqMessage`, `LikeMessage`, `WebcastLikeMessage`.
   - Với hai loại mới:
     - `payload = fields(_value(envelope, 2))`, `common = fields(_value(payload, 1))`, `room = str(_integer(common, 3) or '')`.
     - `value = payload[3][-1] if 3 in payload and isinstance(payload[3][-1], int) else None`.
     - Chỉ append `RoomStatsUpdate` khi `value is not None`.
   - Vẫn nằm trong `try/except` sẵn có.
3. `LiveChatClient.__init__` thêm keyword `on_stats=None`. Trong `_deliver`:
   - Tách `RoomStatsUpdate` ra **trước** bước lọc trùng `message_id`.
   - Bỏ update có `room_id` khác `self.room_id`. `room_id` rỗng thì nhận.
   - Gộp giá trị cuối khác `None` của từng loại trong batch, gọi `on_stats(merged)` đúng 1 lần nếu có giá trị và `on_stats` không phải `None`.
   - Phần chat/gift đi tiếp như cũ.
4. Không đổi vòng kết nối, heartbeat, retry hay ký.

### 4.2 `Libs/accounts.py` và `TiktokStreamKeyGenerator.py`

1. `Libs/accounts.py`:
   - Thêm `"stats_source"` vào `PROFILE_KEYS`.
   - Thêm:
     ```python
     STATS_SOURCES = ("socket", "poll")  # spec 004 D3: socket is the default
     def stats_source(value):
         return value if value in STATS_SOURCES else "socket"
     ```
2. Combo `self.stats_source_combo` trong card Stats, hàng 3, cột 2 (label "Source") và cột 3 (combo):
   - Các mục: `("Live socket", "socket")`, `("Poll every 15 s", "poll")`.
   - Tooltip giải thích Live socket: 0 request, chỉ có người xem và lượt thích. Poll: đủ số, khoảng 480 request/giờ khi mở tab Stats.
   - Dùng `setAccessibleName`, `setFixedHeight(36)`, `allow_horizontal_shrink` như các combo khác.
   - Nối `currentIndexChanged` với `on_stats_source_changed`.
3. `save_config`: `"stats_source": self.stats_source_combo.currentData()`. `load_config`: chọn theo `stats_source(data.get('stats_source'))`. Khi nạp, chặn signal (`blockSignals`) để không lưu ngược.
4. Hằng và state:
   - Signal `chat_stats_received = Signal(object)` cạnh `chat_messages_received`, nối với `on_chat_stats`.
   - `self._socket_stats = None`: dict `{'room_id', 'viewers', 'likes'}`.
   - Helper `_stats_from_socket()` trả về `self.stats_source_combo.currentData() != "poll"`.
5. `sync_chat`:
   - Luôn truyền `on_stats=lambda update: emit(self.chat_stats_received, update)`. Đổi nguồn thì không cần kết nối lại socket.
   - Khi `identity` đổi thì `self._socket_stats = None`.
   - `stop_chat()` đặt `self._socket_stats = None` (D8).
6. `on_chat_stats(result)`:
   - Bỏ nếu generation cũ hoặc `chat_client is None` (giống `on_chat_messages`).
   - Lần đầu cho kết nối hiện tại (`_socket_stats is None`) thì in log D9.
   - Gộp vào `_socket_stats` (giữ giá trị cũ cho field `None`), `room_id = str(self.current_room_id)`.
   - Nếu `_stats_from_socket()`, ghi `live_viewer_count_output` hoặc `like_count_output` bằng `format_stat_value` cho field có giá trị, và `live_status_stats_output` = "Live" nếu `is_live`.
   - **Dòng trạng thái:** dùng tooltip của `live_viewer_count_output`, hoặc label nhỏ "Updated HH:MM:SS from live socket" nếu dễ thêm vào card. Không bắt buộc label riêng, ưu tiên ít code.
7. `sync_realtime_stats_timer`: thêm điều kiện `not self._stats_from_socket()` vào `should_run`. Phần còn lại giữ nguyên.
8. `refresh_realtime_stats`: sau các check sẵn có, thêm `if not force and self._stats_from_socket(): return`. Lượt force (nút Refresh) chạy như cũ, đủ 2 endpoint.
9. `apply_realtime_stats`: không đổi. Lượt force ghi mọi ô, socket ghi đè hai ô sau đó.
10. `on_stats_source_changed()`: thực hiện D7.
    - Lưu: gọi `self.save_config()`, như cách các control khác lưu.
    - Xoá text các ô số.
    - Đặt `setPlaceholderText('—')` cho 4 ô phụ khi chế độ socket, và `''` khi chế độ poll.
    - Gọi `sync_realtime_stats_timer()`.
    - Sang `poll`: nếu `is_live` và tab stats đang mở thì `refresh_realtime_stats()`.
    - Sang `socket`: nếu `_socket_stats` thuộc phòng hiện tại thì ghi lại hai ô.
    - Placeholder cũng phải đúng sau `load_config`: gọi chung một helper `_apply_stats_source_placeholders()`.

## 5. Kiểm thử

- `tests/test_live_chat.py`:
  - Giải mã RoomUserSeq và Like, cả có và không có tiền tố.
  - Field 3 vắng thì không có update.
  - Update khác phòng bị bỏ.
  - `_deliver` gộp nhiều update thành 1 lần `on_stats` với giá trị cuối, và không mất chat/gift cùng batch.
  - `on_stats=None` không lỗi.
  - Sửa test `:102-106`.
- `tests/test_accounts.py`:
  - `stats_source` chỉ nhận `socket` hoặc `poll`; thiếu hay lạ thì về `socket`.
  - Lưu và nạp profile giữ đúng giá trị.
- `tests/test_gui_responsiveness.py`:
  1. Mặc định (profile không có key), cửa sổ ở chế độ socket.
  2. Live, focus, tab stats, chế độ socket: timer stats **không** chạy, `refresh_realtime_stats()` không tạo thread.
  3. `on_chat_stats((gen, RoomStatsUpdate(room, 120, 5000)))`: Live Viewers = "120", Likes = "5,000", ô Live = "Live". Kết quả giống vậy khi đang ở tab khác hoặc không focus.
  4. `refresh_realtime_stats(force=True)` ở chế độ socket vẫn gọi đủ `getRealtimeStats` và `getTrendsStats`.
  5. Đổi combo sang `poll` khi live, focus, tab stats: timer chạy với `REALTIME_STATS_POLL_MS` và có refresh ngay. `on_chat_stats` lúc này không ghi ô.
  6. Generation cũ bị bỏ. `stop_chat()` xoá `_socket_stats`.
  7. Các test cũ đang khẳng định timer stats chạy (`:200`, `:248` và các test của spec 003) phải đặt chế độ `poll` trước (`w.stats_source_combo.setCurrentIndex(w.stats_source_combo.findData('poll'))`), giữ nguyên ý nghĩa.
- **Smoke trên LIVE thật (T3, Sir thực hiện)** — xem tasklist.

## 6. Rủi ro và giới hạn

- **Field number sai, hoặc TikTok không đẩy RoomUserSeq cho socket anchor:**
  - Ô Live Viewers sẽ trống hoặc hiện số vô lý. App không tự chuyển sang poll (theo quyết định của Sir).
  - Cách xử lý: Sir chuyển combo sang `Poll every 15 s`, rồi báo lại để chỉnh field. Smoke T3 phát hiện việc này ngay buổi LIVE đầu.
- **Socket lỗi liên tục:** tối đa khoảng 120 request ký/giờ (retry 30 s), vẫn thấp hơn poll. Dòng trạng thái tab Chat cho thấy đang reconnect.
- Ở chế độ socket, Views, Comments, Shares và New Fans trống, trừ khi bấm **Refresh Stats**.
- Phòng rất vắng có thể lâu mới có RoomUserSeq. Live Viewers giữ số cũ hoặc trống tới lúc có số.
