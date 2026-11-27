# Spec 003 — Giảm request RapidAPI của panel: poll theo tab và cache khi đổi account

Trạng thái: chốt với Sir 2026-11-27. Tiếp nối spec 002 (`specs/002-reduce-rapidapi-usage.md`).

Gồm hai phần độc lập:
- **Phần A (mục 0–5):** Stats/Audience chỉ poll khi đang mở đúng tab.
- **Phần B (mục 6–9):** Đổi qua lại giữa các account không tải lại thông tin account và chi tiết vi phạm nếu dữ liệu còn mới.

## 0. Vấn đề (hệ quả nghiệp vụ)

Khi Sir đang live và để cửa sổ panel trên màn hình (focus), panel vẫn gọi các endpoint hiển thị số liệu mỗi 15 giây, **dù Sir đang ở tab LIVE hay Chat và không nhìn vào số liệu đó**. Mỗi lần gọi cần một chữ ký RapidAPI (1 POST `/signatures`):

| Nguồn | Request mỗi lượt | Nhịp | Mỗi giờ khi live + focus |
|---|---|---|---|
| Stats (`getRealtimeStats` + `getTrendsStats`) | 2 | 15 s | ~480 |
| Audience (`getOnlineAudience`) | 1 | 15 s | ~240 |

Tổng khoảng 720 request mỗi giờ bị tiêu cho dữ liệu không ai xem, trong khi lúc live Sir thường ngồi ở tab Chat. Chat không bị ảnh hưởng: nó chỉ ký 1 lần lúc kết nối (`Libs/live_chat.py:351`), sau đó chạy qua websocket không cần ký.

## 1. Hiện trạng code (đã quét)

- Workspace có 5 tab là các trang trong một `QStackedWidget` tên `self.workspace_stack`: `live`, `chat`, `stats`, `audience`, `safety` (`TiktokStreamKeyGenerator.py:4166-4208`). Dict `self.workspace_pages[key]` giữ widget trang. Tab đang mở là `self.workspace_stack.currentWidget()`.
- Mọi lần chuyển tab đều đi qua `show_workspace_view(key)` (`:4499`): Pivot `currentItemChanged` gọi hàm này (`:4207`). Khi ẩn một tab đang mở, `set_workspace_view_visible` cũng gọi `show_workspace_view('live')` (`:4517-4518`), và `restore_workspace_views` cũng vậy. Biến `changed` ở `:4502` cho biết trang có đổi thật hay không.
- Dữ liệu stats chỉ để hiển thị: `apply_realtime_stats` (`:4877`) chỉ ghi vào các ô của card "Realtime Stats", và card này nằm trong trang `stats` (`:3984`, `:4196`). Không có logic nghiệp vụ nào (phát hiện hết live, cảnh báo...) đọc kết quả stats.
- Dữ liệu audience chỉ để hiển thị: `apply_audience_safety` (`:5306`) ghi tổng số và danh sách người xem vào card "Online Audience" thuộc trang `audience` (`:4045`).
- Timer stats: `sync_realtime_stats_timer` (`:4789`) chạy khi `ENABLE_STUDIO_STATS_POLLING and app_in_focus and is_live and current_room_id`. `refresh_realtime_stats` (`:4804`) bỏ qua lượt không-force khi không focus (`:4831`). Mỗi lượt gọi 2 endpoint (`:4849`, `:4856`).
- Timer audience/safety: `sync_audience_safety_timer` (`:4902`) chạy khi có cookie và focus. Nhịp là `AUDIENCE_SAFETY_LIVE_POLL_MS` (15 s) khi live, `IDLE_VIOLATION_POLL_MS` (5 phút) khi không live. Nếu chưa có chi tiết vi phạm (`_safety_fetched_at is None`), hoặc chi tiết idle đã cũ, hàm lên lịch tải ngay `single_shot(self, 0, lambda: self.refresh_audience_safety(force=self.is_live))` (`:4914-4916`, theo BUG-002).
- `refresh_audience_safety` (`:5227`):
  - Lấy audience khi `can_fetch_audience = ENABLE_ONLINE_AUDIENCE_POLLING and is_live and room_id and app_in_focus` (`:5237-5242`).
  - Khi live mà không force thì bỏ qua kiểm tra vi phạm (`skip_safety`, `:5245`). Nếu đồng thời không lấy audience thì chỉ gọi `_show_agent_safety()` rồi return, không tạo thread (`:5246-5248`).
  - Khi không lấy audience, chuỗi `bottom_notice` hiện "Audience panel paused (app not focused)…" (`:5285`).
- `sync_polling_focus` (`:6093`): khi focus trở lại và đang live, gọi `refresh_realtime_stats()` và `refresh_audience_safety()` để cập nhật ngay.
- Test liên quan nằm trong `tests/test_gui_responsiveness.py`:
  - `test_live_panel_leaves_violation_checks_to_the_agent` (`:169`)
  - `test_poll_cadence_follows_focus_and_live_state` (`:188`)
  - `test_empty_or_stale_safety_details_fetch_immediately` (`:206`)
  - `test_stats_success_and_failure_restore_mode_control_after_end` (`:225`)
  - Cửa sổ mới tạo luôn mở tab `live`, nên các test đang khẳng định timer stats/audience chạy khi live sẽ phải mở tab tương ứng trước.

## 2. Quyết định đã chốt

- **D1 — Stats chỉ poll khi tab `stats` đang mở.** Điều kiện chạy timer và điều kiện cho lượt refresh không-force đều thêm "tab stats đang mở". Nút **Refresh Stats** (force) vẫn chạy như cũ.
- **D2 — Audience chỉ lấy khi tab `audience` đang mở.** `can_fetch_audience` thêm điều kiện tab audience đang mở. Khi live, timer audience/safety chỉ chạy khi tab audience đang mở, vì lúc live timer này chỉ còn việc lấy audience (spec 002 D6 đã bỏ kiểm tra vi phạm định kỳ khi live).
- **D3 — Kiểm tra vi phạm khi KHÔNG live giữ nguyên, không phụ thuộc tab.** Lý do: lượt kiểm tra này (5 phút một lần, khoảng 3 request) có thể bật popup vi phạm mới và nháy taskbar (`new_violation_detected`, `flash_taskbar` ở `:5338-5342`). Đây là cảnh báo, không chỉ là hiển thị, và chi phí thấp.
- **D4 — Khi live, lần tải chi tiết vi phạm đầu tiên (`force=True`, khi `_safety_fetched_at is None`) chỉ chạy lúc tab `audience` hoặc `safety` đang mở.** Chi tiết vi phạm chỉ nằm trong tab Safety, nên không có lý do tải khi Sir ở tab LIVE/Chat. Khi live, mở tab Safety không bật timer định kỳ: dòng trạng thái vẫn lấy từ agent (`_show_agent_safety`, không tốn request).
- **D5 — Chuyển tab thì cập nhật ngay.** Trong `show_workspace_view`, khi `changed` là True (kể cả lúc `_workspace_restoring`), gọi `sync_realtime_stats_timer()` và `sync_audience_safety_timer()`. Sau đó, nếu đang live và tab mới là `stats` thì gọi `refresh_realtime_stats()`, nếu là `audience` thì gọi `refresh_audience_safety()`. Cách này giống phần catch-up trong `sync_polling_focus`: mở tab là có số mới ngay, không phải đợi 15 giây.
- **D6 — Giữ nguyên cách gate theo focus.** Cả hai điều kiện đều phải đúng: focus và đúng tab. `sync_polling_focus` không cần sửa, vì các hàm refresh tự kiểm tra tab cho lượt không-force.
- **D7 — Đổi chuỗi `bottom_notice` khi live mà không lấy audience** thành `"Audience paused (open the Audience tab or focus the app). Violations are still monitored."`. Chuỗi "Not live…" giữ nguyên.

Phương án đã loại:
- **Giảm nhịp chung (ví dụ 30 s) thay vì gate theo tab:** vẫn tốn request cho dữ liệu không ai xem, và số trên tab đang xem lại chậm hơn. Loại.
- **Gate cả kiểm tra vi phạm idle theo tab Safety:** sẽ mất cảnh báo popup khi Sir ở tab khác lúc không live. Loại (D3).
- **Dùng `isVisible()` của card thay vì `currentWidget()`:** `isVisible()` còn phụ thuộc cửa sổ có bị minimize hay không, trộn lẫn với cơ chế focus sẵn có, khó test. Dùng `workspace_stack.currentWidget()`. Loại.

## 3. Thiết kế

Chỉ sửa `TiktokStreamKeyGenerator.py`:

1. Helper:
   ```python
   def _workspace_view_shown(self, key):
       stack = getattr(self, "workspace_stack", None)
       return stack is not None and stack.currentWidget() is self.workspace_pages.get(key)
   ```
   Dùng `getattr` vì các timer có thể được sync trước khi workspace dựng xong. `workspace_pages` cũng phải đọc an toàn: nếu chưa có thì trả False.
2. `sync_realtime_stats_timer`: `should_run = bool(self.is_live and self.current_room_id and self._workspace_view_shown("stats"))`.
3. `refresh_realtime_stats`: sau phần kiểm focus (`:4831`), thêm `if not force and not self._workspace_view_shown("stats"): return`.
4. `refresh_audience_safety`: `can_fetch_audience` thêm `and self._workspace_view_shown("audience")`. Đổi `bottom_notice` theo D7.
5. `sync_audience_safety_timer`:
   - `should_run = cookie and focus and (not self.is_live or self._workspace_view_shown("audience"))`.
   - Lần tải ngay theo `_safety_fetched_at`:
     - Không live: giữ nguyên (theo D3).
     - Live: chỉ khi `last is None` và tab `audience` hoặc `safety` đang mở (D4). Việc này phải nằm ngoài nhánh `should_run`, vì tab Safety không bật timer.
   - Nhánh không chạy vẫn `stop()` timer.
6. `show_workspace_view`: thực hiện D5. Không gọi refresh khi `changed` là False.

Ước tính khi live + focus:

| Tab đang mở | Trước | Sau |
|---|---|---|
| LIVE / Chat | ~720/h | 0 |
| Stats | ~720/h | ~480/h |
| Audience | ~720/h | ~240/h |
| Safety | ~720/h | 0 (cộng 1 lần tải chi tiết nếu chưa có) |

## 4. README

Mục `## RapidAPI usage`, bảng nguồn request (`README.md:102`): dòng "Realtime stats and audience (panel)" tách thành 2 dòng:
- Stats: mỗi 15 s, chỉ khi cửa sổ focus và đang mở tab Stats, khoảng 480/giờ.
- Audience: mỗi 15 s, chỉ khi focus và đang mở tab Audience, khoảng 240/giờ.

Thêm một câu: ngồi ở tab LIVE hoặc Chat trong lúc live thì panel không tốn request RapidAPI. Ví dụ ước tính tháng ở `README.md:107` giả định panel đang minimize, nên không đổi.

## 5. Ràng buộc

- Memory `BUG-002`: mọi lời gọi hoãn trên cửa sổ dùng `single_shot(self, ...)`, không dùng `QTimer.singleShot` trần.
- Không đổi agent (`Libs/stream_agent.py`), không đổi nhịp các hằng của spec 002.
- Không đổi hành vi nút Refresh (force).

---

# Phần B — Cache khi đổi account

## 6. Vấn đề (hệ quả nghiệp vụ)

Mỗi lần Sir bấm sang account khác trong danh sách bên trái, panel tải lại từ đầu thông tin account và chi tiết vi phạm, kể cả khi vừa xem account đó vài giây trước. Đổi qua lại A → B → A → B mười lần tốn khoảng 90 request RapidAPI cho dữ liệu gần như không đổi.

Số request mỗi lần đổi account (đếm theo code):

| Việc | PC | Android |
|---|---|---|
| `getAccountInfo` | 6: passport `account/info/v2`, `region_check`, `room/create_info`, `game/basic/create_info` scene 2, scene 1, `threshold/check` (`TiktokStreamKeyGenerator.py:2156-2216`, `:676`) | ~5: passport, `region_check`, `create_info`, scene 1, `threshold/check` (`:2285-2303`, `:2275-2280`) |
| Kiểm tra vi phạm ngay lập tức | ~3 (`getViolationStatus` kèm chi tiết) | ~3 |
| **Tổng** | **~9** | **~8** |

## 7. Hiện trạng code (đã quét)

- `switch_account` (`:5801`):
  - `_reset_account_state()` xoá tên, trạng thái, `can_go_live` và dual layout.
  - `clear_output_fields()` xoá ô vi phạm và đặt `_safety_fetched_at = None` (`:4746`).
  - Sau đó gọi `refresh_account_info(show_errors=False)` (`:5832`), tức là luôn tải mới.
  - Vì `_safety_fetched_at` là None, `sync_audience_safety_timer` lên lịch kiểm tra vi phạm ngay (spec 002).
- `refresh_account_info` (`:6411`) chạy `getAccountInfo` trong thread. Kết quả đi qua `on_account_info_loaded` (`:6387`), hàm này kiểm `request_id` để bỏ kết quả của account cũ, rồi gọi `apply_account_info(info)` (`:6489`).
- `apply_account_info(info)` hiển thị tên, trạng thái, `can_go_live`, dual layout và đồng bộ registry. Nó chỉ cần dict `info`, nên áp lại dict cũ là dựng lại được đúng giao diện.
- Phần vi phạm trong `apply_audience_safety` (`:5327-5346`) hiển thị trạng thái và bảng, đồng thời so `active_violation_ids` để bật popup vi phạm mới.
- Các đường tải account info khác: nút Refresh (`:3827`), import cookies (`:5882`, `:5901`), login (`:6817`, `:7484`), đổi chế độ thiết bị (`:5547`, `:5650`), khởi động (`:3383`), cookies thay đổi trong Manage accounts (`:5784`). Tất cả là lúc dữ liệu có thể đã đổi thật, nên phải tải mới.
- `on_agent_state_changed(account_id, snapshot)` (`:6332`) chạy khi agent của **bất kỳ** account nào đổi trạng thái (bắt đầu live, kết thúc...).

## 8. Quyết định đã chốt

- **D8 — Cache thông tin account trong bộ nhớ, theo account, sống 10 phút.**
  - Key là `(account_id, device_type, cookie_file_path)`. Đổi chế độ PC/Android hoặc đổi file cookies sẽ không trúng cache cũ.
  - Chỉ đường `switch_account` được đọc cache. Mọi đường khác ở mục 7 vẫn tải mới và ghi đè cache.
  - Cache chỉ nằm trong bộ nhớ, không ghi đĩa. Mở lại app thì tải mới, vì sau khi tắt app trạng thái account có thể đã đổi.
- **D9 — Xoá cache của một account khi:**
  - agent của account đó đổi trạng thái (`on_agent_state_changed`), vì live hoặc kết thúc live làm `can_go_live` và hạn chế thay đổi;
  - `reload_current_account` báo cookies của account đó vừa đổi;
  - lần tải mới bị lỗi.
- **D10 — Nhớ chi tiết vi phạm theo account.**
  - Lưu `safety` đã tải gần nhất cùng thời điểm tải.
  - Khi đổi sang account có bản lưu chưa quá `IDLE_VIOLATION_POLL_MS` (5 phút): hiển thị lại bản lưu, khôi phục `active_violation_ids`, `last_active_violation_count` và `_safety_fetched_at` theo thời điểm tải gốc.
  - Nhờ vậy `sync_audience_safety_timer` không tải ngay. Khi bản lưu đủ 5 phút tuổi thì logic "chi tiết idle đã cũ" của spec 002 tự tải lại.
  - Lúc hiển thị lại không bật popup vi phạm mới, vì đó là dữ liệu Sir đã thấy.
  - Account đang live: dòng trạng thái vẫn lấy từ agent (`_show_agent_safety`).
- **D11 — Thời hạn 10 phút cho thông tin account.**
  - Thông tin account (tên, sẵn sàng live, ban/hạn chế, dual layout) hiếm khi đổi trong vài phút, và D9 đã xử lý các lúc nó có thể đổi.
  - Cảnh báo vi phạm/ban vẫn có đường riêng: kiểm tra vi phạm idle 5 phút (giữ nguyên) và agent khi live.
  - Nút **Refresh Account Info** luôn tải mới.

Phương án đã loại:
- **Cache vĩnh viễn đến khi bấm Refresh:** trạng thái `can_go_live` có thể sai lâu nếu TikTok hạn chế account trong lúc app mở. Loại.
- **Ghi cache ra đĩa:** dữ liệu cũ sau khi khởi động lại dễ gây hiểu nhầm, và lợi ích nhỏ (chỉ 1 lần tải lúc mở app). Loại.
- **Không tải gì khi đổi account, chỉ dùng tên trong registry:** mất trạng thái `can_go_live`, mà nút Go Live phụ thuộc vào nó. Loại.

## 9. Thiết kế phần B

Chỉ sửa `TiktokStreamKeyGenerator.py`:

1. Hằng `ACCOUNT_INFO_CACHE_SECONDS = 600` cạnh `ACCOUNT_INFO_TIMEOUT_MS` (`:213`).
2. Trong `__init__`, cạnh `_safety_fetched_at`, thêm hai dict:
   - `self._account_info_cache = {}`, kiểu `{(account_id, device_type, cookie_path): (monotonic, info)}`;
   - `self._safety_cache = {}`, kiểu `{account_id: (monotonic, safety)}`.
3. `_account_info_cache_key()` trả `(self.account_id, self.device_type, self.get_cookies_path())`.
4. `on_account_info_loaded`: khi dữ liệu hợp lệ, trước `apply_account_info(info)` thì ghi `self._account_info_cache[key] = (time.monotonic(), info)`.
5. `handle_account_info_error`: xoá entry của key hiện tại.
6. `switch_account`: thay `self.refresh_account_info(show_errors=False)` bằng:
   - nếu cache trúng và tuổi nhỏ hơn `ACCOUNT_INFO_CACHE_SECONDS`, gọi `self.apply_account_info(info)` và in log `account info from cache age=Ns`;
   - nếu không, gọi `refresh_account_info(show_errors=False)` như cũ.

   Việc khôi phục vi phạm theo D10 phải làm **trước** `apply_agent_snapshot` / `check_cookies`, tức là trước lúc `sync_audience_safety_timer` có thể chạy.
7. `on_agent_state_changed`: xoá mọi entry `_account_info_cache` có `key[0] == account_id`. `reload_current_account` làm tương tự khi `self.account_id in cookies_updated`.
8. Tách phần hiển thị vi phạm của `apply_audience_safety` (`:5330-5346`) thành `_apply_safety_details(safety, *, alert=True)`:
   - `alert=False` thì không emit `new_violation_detected` và không `flash_taskbar`;
   - `apply_audience_safety` gọi với `alert=True` và ghi `self._safety_cache[self.account_id] = (now, safety)`.
9. Hàm khôi phục `_restore_cached_safety()`, gọi trong `switch_account` ngay sau `clear_output_fields()` và sau khi đã gán `self.account_id` mới. Nếu bản lưu còn mới thì:
   - gọi `_apply_safety_details(safety, alert=False)`;
   - đặt `_safety_fetched_at` bằng thời điểm tải gốc.
   - Nếu account đang live, dòng trạng thái sẽ được `_show_agent_safety` ghi đè như hiện tại.

Ước tính sau khi làm: đổi qua lại giữa 2 account trong vòng 5 phút tốn 0 request. Từ 5 đến 10 phút: khoảng 3 request (chỉ kiểm tra vi phạm). Sau 10 phút: như cũ, khoảng 9.

Ràng buộc phần B:
- Không log nội dung `info` hay `safety` (có thể chứa thông tin account); chỉ log tuổi cache.
- Hoãn lời gọi trên cửa sổ dùng `single_shot` (BUG-002).
