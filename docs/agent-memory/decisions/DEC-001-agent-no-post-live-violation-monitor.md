# DEC-001: Agent không theo dõi vi phạm sau khi live kết thúc

- Status: accepted
- Type: decision
- Scope: `Libs/stream_agent.py` (`StreamAgent._finish_live`, `LINGER_EXIT_MS`), nhãn trạng thái `lingering` trong `TiktokStreamKeyGenerator.py`
- Created: 2026-11-30
- Supersedes: `none` (thay D12 của `specs/001-multi-account-multi-stream-telegram-installer.md`)

## Context

Theo D12 (spec 001), sau khi live kết thúc agent ở lại 30 phút với trạng thái "Ending soon (monitoring)" và kiểm tra vi phạm mỗi 60 s. Mỗi lần kiểm tra tốn 2–4 request RapidAPI, nên mỗi buổi live tốn thêm khoảng 60–120 request. Sir tự kiểm tra vi phạm sau live, chỉ cần cảnh báo khi đang live.

## Decision

Khi live kết thúc (End, TikTok tắt phòng, proxy chết), `_finish_live` dừng timer `safety` và agent thoát sau `LINGER_EXIT_MS = 15_000`. Agent chỉ chờ 15 s để kịp trả lời lệnh `end` và gửi Telegram "TikTok ended live" (gửi bằng daemon thread). Trạng thái `lingering` vẫn được giữ, nhãn đổi thành "Ending". Start mới trong 15 s này vẫn dùng lại agent và bật lại kiểm tra vi phạm.

## Alternatives considered

- Giữ 30 phút nhưng giãn kiểm tra: vẫn tốn quota cho việc Sir không cần.
- Thoát ngay (0 ms): có thể làm mất tin Telegram đang gửi dở và reply của `end`.

## Consequences

- Không còn request RapidAPI kiểm tra vi phạm sau live, và không còn cảnh báo Telegram cho vi phạm TikTok công bố muộn.
- Không khôi phục hành vi linger 30 phút nếu Sir chưa yêu cầu.
