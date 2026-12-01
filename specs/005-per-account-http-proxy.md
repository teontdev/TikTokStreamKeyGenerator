# Spec 005 — Proxy HTTP riêng cho từng tài khoản (API, chat, đẩy video RTMP)

Ngày chốt: 2026-12-01. Người đọc spec này không thấy cuộc trao đổi tạo ra nó; mọi quyết định cần thiết nằm ở mục 3.

## 0. Vấn đề (hệ quả nghiệp vụ)

Sir chạy nhiều tài khoản live trên cùng một máy. Hiện mọi tài khoản ra Internet bằng cùng một IP công cộng, nên TikTok thấy tất cả phòng live, mọi lần đăng nhập và mọi kết nối chat đến từ một địa chỉ. Sir muốn mỗi tài khoản đi ra bằng một IP riêng, cố định.

Hạ tầng của Sir: một NAS trong LAN chạy 3proxy, gói cước đa phiên PPPoE. Mỗi cổng 3proxy ứng với một phiên PPPoE, tức một IP công cộng. 3proxy hỗ trợ cả HTTP proxy và SOCKS5. Băng thông không tính tiền.

Mục tiêu: mỗi tài khoản có một ô "Proxy". Khi ô này có giá trị, **toàn bộ lưu lượng tới TikTok của tài khoản đó** đi qua proxy; proxy hỏng thì báo lỗi chứ không bao giờ lặng lẽ đi thẳng bằng IP nhà.

## 1. Hiện trạng code (đã quét ngày 2026-12-01)

Thuật ngữ: trong code hiện tại chữ "proxy" (`proxy_port`, `_Proxy`, `ffmpeg_sei_proxy`) chỉ **proxy SEI nội bộ**, tức trạm trung chuyển video chạy trên chính máy này: OBS đẩy vào `127.0.0.1`, trạm chèn chữ ký khung hình rồi đẩy tiếp lên TikTok. Nó không phải proxy mạng. Spec này dùng tên `net_proxy` cho proxy mạng để không lẫn.

Chưa có proxy mạng ở bất kỳ đâu. Lưu lượng TikTok của một tài khoản phát ra từ ba kênh, ở ba tiến trình:

| Kênh | Tiến trình | Dẫn chứng |
|---|---|---|
| API HTTPS | GUI và agent | Bốn hàm `_new_http_session()` tạo phiên `curl_cffi` không có proxy: `TiktokStreamKeyGenerator.py:139`, `Libs/device_gen.py:27`, `Libs/domain_routing.py:12`, `Libs/mobile_device_gen.py:253`. `TiktokStreamKeyGenerator.py:145` (`_http_get`) gọi GET một lần không qua phiên. |
| Chat WebSocket | GUI | `Libs/live_chat.py:427` mở kết nối `wss://` bằng `websockets.sync.client.connect`, không truyền `proxy`. |
| Đẩy video RTMP | ffmpeg, con của tiến trình SEI proxy, cháu của agent | `Libs/ffmpeg_sei_proxy.py:378` (`ffmpeg_push_cmd`) dựng lệnh ffmpeg đẩy thẳng tới URL TikTok; `:588` (`output_factory`) khởi chạy lệnh đó khi OBS bắt đầu gửi dữ liệu. |

Các sự thật khác mà thiết kế dựa vào:

- **Mỗi tài khoản một agent.** `Libs/agent_client.py:29` khởi chạy tiến trình `--agent --account <id>`; `Libs/stream_agent.py:736` (`run_agent`) là điểm vào, biết `account_id` ngay từ đầu. Agent giữ heartbeat, pause/resume/end và kiểm tra vi phạm.
- **GUI chỉ gắn với một tài khoản tại một thời điểm.** `TiktokStreamKeyGenerator.py:5887` (`switch_account`) đổi tài khoản đang chọn và từ chối khi đang có tác vụ nền chính (`_foreground_task`), đang khởi tạo thiết bị hoặc đang khởi động proxy SEI.
- **Đăng nhập luôn vào tài khoản đang chọn.** Tài khoản được tạo trước (`Libs/account_manager_ui.py:137` "Add empty account"), sau đó mới đăng nhập (`TiktokStreamKeyGenerator.py:6855` `start_login`). `LiveStudioBrowserLoginClient` (`:2518`) dùng `_new_http_session()`. Vì vậy lúc đăng nhập đã biết proxy của tài khoản.
- **`Stream` là lớp gọi API TikTok.** `TiktokStreamKeyGenerator.py:532`: `:542` tạo phiên, `:543` gọi `build_common_headers(self.s)` (có thể gọi mạng), `:554` mới tính `self.cookies_path`. Có khoảng 9 chỗ dựng `Stream(...)` (ví dụ `:5504`, `:5543`, `:5560`, `:6265`, `:6559`, `:7671`), chỗ nào cũng truyền `cookies_path`.
- **Một số lời gọi TikTok không qua `Stream`.** `fetch_game_tags` (`:2875`) gọi `resolve_webcast_base_url()` và `build_common_headers()` không truyền phiên; đăng ký thiết bị (`:5695`) gọi `register_desktop_device_identifiers` / `register_mobile_device_identifiers`. Các hàm này tự tạo phiên bằng `_new_http_session()` của module mình.
- **Hồ sơ tài khoản** nằm trong registry của `AccountStore` (`Libs/accounts.py:157` tạo bản ghi gồm `id`, `label`, `cookies_path`, `proxy_port`…; `:180` `update(account_id, **fields)` ghi thêm trường bất kỳ). `proxy_port` là cổng của proxy SEI nội bộ, không liên quan spec này.
- **Agent truyền biến môi trường cho SEI proxy.** `Libs/stream_agent.py:477-482` sao chép `os.environ`, thêm `RAPIDAPI_KEY`, rồi `Popen`. `:472` ghi nguyên dòng lệnh vào log (chỉ che URL `rtmp(s)://`), nên **không được đưa mật khẩu proxy vào tham số dòng lệnh**.
- **Đường lui không có SEI proxy.** `Libs/stream_agent.py:425-427` chạy ffmpeg trần khi không tìm thấy `ffmpeg_sei_proxy.py`.
- **URL đẩy** có thể là `rtmp://` hoặc `rtmps://` (`Libs/stream_agent.py:196` chấp nhận cả hai).
- **Lưu lượng không phải TikTok** dùng `requests.post`/`get` cấp module, không qua bốn hàm tạo phiên: RapidAPI (`Libs/signers.py:178`, `Libs/XFrameSign.py:163`), Telegram (`Libs/telegram_notify.py:65`), kiểm tra cập nhật (`Updater.py:13`).
- **Thư viện và ffmpeg đã kiểm tra trên máy:** `websockets` 16.1.1 có tham số `proxy` trong `connect`; `curl_cffi` 0.17.0; `python-socks` chưa cài; ffmpeg đi kèm (`N-129308`, bản master của BtbN) có `-rtmp_tcurl` nhưng **không có tùy chọn proxy nào cho RTMP**.

## 2. Quyết định đã chốt với Sir

| # | Quyết định | Lý do |
|---|---|---|
| D1 | Làm proxy trong app theo tài khoản, không làm "ghim IP nguồn + MikroTik định tuyến". | Sir tự dựng 3proxy trên NAS nên không tốn tiền băng thông, và proxy trong app dùng được ở mọi mạng, không phụ thuộc cấu hình router. |
| D2 | Chỉ hỗ trợ **HTTP proxy (lệnh CONNECT)**. Không làm SOCKS5. | Xem mục 2.1. 3proxy của Sir có sẵn dịch vụ HTTP. |
| D3 | Định dạng nhập là `ip:port:user:pass`; cho phép `ip:port` khi proxy không cần xác thực. | Sir yêu cầu. |
| D4 | Proxy hỏng thì **báo lỗi và dừng**, không bao giờ tự chuyển sang đi thẳng. | Tự chuyển thì live không rớt nhưng lộ IP nhà đúng lúc Sir không biết. |
| D5 | RapidAPI, Telegram, kiểm tra cập nhật **đi thẳng**, không qua proxy. | Không liên quan danh tính tài khoản TikTok; đỡ phụ thuộc NAS. |
| D6 | Mật khẩu proxy không xuất hiện trong log, dòng lệnh, thông báo lỗi hay bảng giao diện. | Cùng tinh thần `BUG-001` (không log thứ chứa secret). |
| D7 | Không cho sửa proxy khi tài khoản đang "Running" (agent đang giữ live). | Agent đọc proxy lúc khởi động. Sửa giữa chừng làm GUI và agent ra hai IP khác nhau cho cùng một tài khoản. |
| D8 | Có nút **Check IP** trong hộp thoại quản lý tài khoản, cho biết IP công cộng mà tài khoản đang chọn đi ra. | Sir yêu cầu (2026-12-01), để xác nhận proxy chạy đúng mà không phải mở log 3proxy. |

### 2.1 Vì sao HTTP CONNECT an toàn ngang SOCKS5 (trả lời câu hỏi của Sir)

CONNECT nghĩa là app nói với proxy "mở giúp một đường ống TCP tới `host:port`", sau đó proxy chỉ bơm byte hai chiều mà không đọc hay sửa nội dung. SOCKS5 làm đúng việc đó bằng một kiểu bắt tay khác.

- **TikTok thấy gì:** một kết nối TCP từ IP công cộng của NAS, trong cả hai trường hợp. TikTok không phân biệt được proxy loại nào.
- **Rò header:** HTTP proxy chỉ chèn header kiểu `Via`/`X-Forwarded-For` khi chuyển tiếp HTTP thường. Mọi lưu lượng TikTok của app là HTTPS, WSS hoặc RTMP, đều đi trong đường ống CONNECT, nên proxy không chèn được gì.
- **Mã hóa:** API và chat vẫn TLS đầu-cuối tới TikTok. RTMP thường (`rtmp://`) không mã hóa dù đi thẳng hay qua proxy nào.
- **Xác thực proxy:** cả hai kiểu đều gửi user/pass dạng đọc được trên LAN. Ngang nhau.
- **DNS:** với CONNECT, tên miền TikTok luôn được phân giải trên NAS. Với SOCKS5 còn phải chọn đúng biến thể `socks5h` mới được như vậy, nên CONNECT ít chỗ sai hơn.
- **Khác biệt thật sự:** SOCKS5 chở được UDP. App không dùng UDP.

Phương án đã loại:

- **SOCKS5:** phải thêm thư viện `python-socks` cho chat và viết thêm phần bắt tay SOCKS cho đường hầm RTMP, không đổi lại lợi ích an toàn nào. Thêm sau được nếu Sir cần dùng proxy ngoài chỉ có SOCKS.
- **Ghim IP nguồn + MikroTik:** ít code hơn nhưng chỉ chạy ở mạng có router cấu hình sẵn, và ghim theo MAC không phân biệt được nhiều luồng trên một máy (một máy chỉ có một MAC).
- **Chỉ API qua proxy, video đi thẳng:** video của mọi tài khoản vẫn ra chung IP nhà, mất tác dụng.
- **Đặt biến môi trường `HTTPS_PROXY` cho cả tiến trình:** kéo cả RapidAPI/Telegram vào proxy (trái D5) và không dùng được cho RTMP.

## 3. Thiết kế

### 3.1 `Libs/net_proxy.py` (module mới, thuần Python, không import Qt)

```python
def parse(text) -> str            # chuẩn hoá; '' nếu rỗng; ValueError nếu sai định dạng
def to_url(text) -> str           # 'http://user:pass@ip:port' (user/pass qua urllib.parse.quote(safe='')); '' nếu rỗng
def mask(text) -> str             # 'ip:port', không bao giờ có user/pass
def set_active(text) -> None      # proxy mặc định của cả tiến trình
def active_url() -> str
def apply(session, text=None)     # gắn proxy vào phiên; text=None nghĩa là dùng proxy mặc định của tiến trình
```

Quy tắc `parse`:

- Cắt khoảng trắng hai đầu. Rỗng trả `''` (tài khoản không dùng proxy, hành vi như hiện tại).
- `text.split(':', 3)` phải ra đúng 2 hoặc 4 phần. Phần 4 (mật khẩu) được phép chứa dấu `:`.
- Host không rỗng, không chứa khoảng trắng, `/` hay `@`. Port là số nguyên 1–65535. Khi có 4 phần thì user không rỗng.
- Không hỗ trợ IPv6. Sai thì `ValueError` với thông báo **không chứa giá trị nhập** (vì giá trị có mật khẩu).

`apply(session, text)`: tính `url = to_url(text)` hoặc `active_url()`; nếu `url` rỗng thì không làm gì; ngược lại đặt proxy cho mọi scheme của phiên. Phiên `curl_cffi` và phiên `requests` đều phải được hỗ trợ; cách đặt cụ thể (thuộc tính `proxies` hay tham số) do T2 xác nhận bằng test proxy giả ở mục 4, không dựa vào phỏng đoán.

Hai lớp gắn proxy, lý do cho từng lớp:

1. **Mặc định theo tiến trình (`set_active`)** phủ mọi lời gọi không qua `Stream` (game tags, đăng ký thiết bị, phân giải domain, đăng nhập QR). Agent chỉ phục vụ một tài khoản; GUI chỉ gắn một tài khoản tại một thời điểm.
2. **Ghi đè theo chủ cookie trong `Stream`** chặn một cuộc đua trong GUI: tác vụ nền của tài khoản cũ (làm mới thông tin, poll stats, chat kết nối lại) có thể dựng `Stream` sau khi Sir đã đổi sang tài khoản khác. Nếu chỉ dùng mặc định theo tiến trình, cookie của tài khoản A sẽ đi qua IP của tài khoản B, đúng thứ cần tránh. `Stream` luôn biết `cookies_path`, nên tra được đúng proxy của chủ cookie.

### 3.2 `Libs/accounts.py`

- Trường mới trong bản ghi tài khoản: `net_proxy` (chuỗi đã qua `parse`, mặc định vắng = không proxy). Ghi bằng `AccountStore.update(account_id, net_proxy=...)` sẵn có.
- Hàm mới `AccountStore.net_proxy_for_cookies(path)`: duyệt `load()`, so `os.path.normcase(os.path.abspath(self.cookies_path(account)))` với đường dẫn truyền vào; khớp thì trả `account.get('net_proxy', '')`, không khớp trả `None`.

### 3.3 Kênh API

- Bốn hàm `_new_http_session()` (mục 1) gọi `net_proxy.apply(session)` trước khi trả phiên.
- `_http_get` (`TiktokStreamKeyGenerator.py:145`) truyền proxy mặc định của tiến trình khi có.
- `Stream.__init__` (`TiktokStreamKeyGenerator.py:532`):
  - chuyển dòng tính `self.cookies_path` (`:554`) lên **trước** khi tạo phiên;
  - tra `AccountStore(os.path.dirname(CONFIG_PATH)).net_proxy_for_cookies(self.cookies_path)`; khác `None` thì `net_proxy.apply(self.s, giá_trị)`, đè lên mặc định; `None` (cookie không thuộc tài khoản nào) thì giữ mặc định của tiến trình;
  - việc này phải xong **trước** `build_common_headers(self.s)` (`:543`) vì hàm đó có thể gọi mạng;
  - lưu `self.proxy_url` (chuỗi URL hoặc `''`) để kênh chat dùng.
  - Lưu ý: nếu giá trị tra được là `''` (tài khoản không proxy) trong khi mặc định tiến trình đang có proxy, phiên của `Stream` này phải **không** dùng proxy mặc định. `apply` cần phân biệt `text=''` (tắt) với `text=None` (dùng mặc định).
- GUI gọi `net_proxy.set_active(account.get('net_proxy', ''))` ở hai nơi: lúc khởi động sau khi xác định tài khoản đang chọn, và trong `switch_account` ngay sau dòng gán `self.account, self.account_id` (`:5910`), trước các lời gọi mạng phía dưới (`check_cookies`, `sync_chat`, `ensure_device_identifiers`, `refresh_account_info`).
- Agent gọi `net_proxy.set_active(...)` trong `run_agent` (`Libs/stream_agent.py:751-754`) ngay sau khi `store.get(account_id)` trả về tài khoản.
- Giá trị `net_proxy` lưu trong registry mà `to_url` không đọc được thì ném `ValueError`: thao tác thất bại, không đi thẳng (D4).

Không sửa `Libs/signers.py`, `Libs/XFrameSign.py`, `Libs/telegram_notify.py`, `Updater.py` (D5).

### 3.4 Kênh chat

`Libs/live_chat.py:427`: khi `getattr(stream, 'proxy_url', '')` khác rỗng thì truyền thêm `proxy=<url>` vào `self.connector(...)`. Khi rỗng thì **không truyền** tham số này, giữ nguyên hành vi hiện tại. `websockets` 16.1 tự làm CONNECT kèm xác thực Basic từ URL.

### 3.5 Kênh video: `Libs/rtmp_tunnel.py` (module mới, chỉ dùng thư viện chuẩn)

ffmpeg không biết đi qua proxy, nên dựng một **đường hầm nội bộ**: ffmpeg đẩy RTMP thường vào một cổng trên `127.0.0.1`; đường hầm mở CONNECT qua proxy tới máy chủ TikTok rồi bơm byte hai chiều. Với TikTok, đây là một kết nối TCP bình thường từ IP của NAS.

```python
def push_target(output_url) -> (local_path_and_query, tcurl, host, port, tls)
def open_upstream(proxy_url, host, port, tls, timeout=15) -> socket
class Tunnel:
    def __init__(self, proxy_url, output_url, log)   # nghe 127.0.0.1:0
    local_url: str      # rtmp://127.0.0.1:<cổng>/<path>?<query> của URL gốc
    tcurl: str          # scheme://host[:port]/app của URL gốc
    def close(self)
```

- `push_target`: tách URL gốc. `tls = scheme == 'rtmps'`. Port mặc định 1935 cho `rtmp`, 443 cho `rtmps`. `tcurl` giữ nguyên scheme, host và port của URL gốc, cộng phần `app`. Quy tắc tách `app` phải khớp cách ffmpeg tự tách, để ffmpeg gửi cùng `app`/`playpath` như khi đẩy thẳng: nếu path có từ ba đoạn trở lên thì `app` là hai đoạn đầu, ngược lại là đoạn đầu. T4 xác nhận quy tắc này bằng test tích hợp với ffmpeg thật (mục 4), không chỉ bằng suy luận.
- `open_upstream`: nối TCP tới proxy; gửi `CONNECT host:port HTTP/1.1`, `Host: host:port`, và `Proxy-Authorization: Basic …` khi URL có user; đọc tới `\r\n\r\n` (giới hạn 8 KB); mã trạng thái khác 200 thì ném `OSError` với thông báo chỉ gồm mã trạng thái. Khi `tls` thì bọc `ssl.create_default_context().wrap_socket(sock, server_hostname=host)`; đường hầm tự làm TLS, ffmpeg chỉ nói RTMP thường với đường hầm.
- `Tunnel`: mỗi kết nối ffmpeg tới cổng nội bộ sinh một `open_upstream` và hai luồng bơm byte. Một phía đóng thì đóng phía kia. `open_upstream` lỗi thì đóng ngay kết nối của ffmpeg và ghi `"[tunnel] upstream failed: <loại lỗi>"` vào log, không kèm URL proxy. Tuyệt đối không có nhánh nối thẳng tới TikTok.

Nối vào luồng hiện có:

- `Libs/stream_agent.py:477-482`: khi `spec.ctx.account.get('net_proxy')` khác rỗng, đặt `env['TTSKG_PUSH_PROXY'] = net_proxy.to_url(...)`. Dùng biến môi trường vì dòng lệnh bị ghi log (`:472`). Khi rỗng thì **xóa** `TTSKG_PUSH_PROXY` khỏi `env` để không thừa hưởng giá trị lạ.
- `Libs/stream_agent.py:420-427`: khi tài khoản có proxy mà phải rơi vào nhánh ffmpeg trần thì ném `RuntimeError` (không có SEI proxy thì không có đường hầm; D4).
- `Libs/ffmpeg_sei_proxy.py:588` (`output_factory`): đọc `os.environ.get('TTSKG_PUSH_PROXY')`. Có giá trị thì tạo `Tunnel`, gọi `ffmpeg_push_cmd(args.ffmpeg, tunnel.local_url, tcurl=tunnel.tcurl)`, và đóng `Tunnel` trong khối `finally` của `_relay_once` (`:612`). `ffmpeg_push_cmd` (`:378`) nhận thêm `tcurl=None`; có giá trị thì chèn `-rtmp_tcurl <tcurl>` ngay trước URL đầu ra.
- Ghi một dòng `"[tunnel] push via proxy <ip:port>"` (dùng `mask`) để Sir đối chiếu khi cần.

Hành vi khi proxy chết giữa live: ffmpeg đẩy mất kết nối, phiên RTMP nội bộ kết thúc, vòng lặp sẵn có ở `Libs/ffmpeg_sei_proxy.py:703-717` mở lại listener cho OBS nối lại. Không thêm cơ chế mới.

### 3.6 Giao diện: `Libs/account_manager_ui.py`

- Thêm cột **Proxy** vào bảng, hiển thị `net_proxy.mask(...)` (chỉ `ip:port`) hoặc trống.
- Thêm nút **Proxy…** cạnh **Rename**, cùng kiểu với `rename` (`:146`): `QInputDialog.getText` với nhãn `Proxy (ip:port:user:pass, để trống = không dùng):`, giá trị ban đầu là chuỗi đang lưu. Qua `net_proxy.parse`; `ValueError` thì `QMessageBox.critical` và không lưu; hợp lệ thì `store.update(account_id, net_proxy=...)` rồi `refresh`.
- Nút **Proxy…** tắt khi không chọn dòng nào, khi `busy`, hoặc khi tài khoản đang Running (`is_running`, `:87`) theo D7.
- Sau khi hộp thoại quản lý tài khoản đóng, cửa sổ chính gọi lại `net_proxy.set_active(...)` cho tài khoản đang chọn (để thay đổi có hiệu lực ngay với GUI). Chỗ mở hộp thoại: tìm `AccountManagerDialog(` trong `TiktokStreamKeyGenerator.py`.

### 3.6b Nút "Check IP" (D8)

Mục đích: Sir chọn một tài khoản, bấm **Check IP**, thấy ngay IP công cộng mà tài khoản đó đi ra và đối chiếu với IP nhà.

- `Libs/net_proxy.py` thêm `check_exit_ip(text, timeout=10) -> str`:
  - Dùng `requests.Session()` mới với `trust_env = False` (không thừa hưởng `HTTPS_PROXY` của máy), áp proxy bằng `apply(session, text)` với `text` là `net_proxy` của tài khoản (`''` = đi thẳng).
  - GET `https://api.ipify.org?format=json`, đọc trường `ip`, kiểm tra bằng `ipaddress.ip_address`, trả chuỗi IP. Không gửi cookie, header TikTok hay bất kỳ thông tin tài khoản nào.
  - Lỗi (proxy từ chối, timeout, trả sai định dạng) thì ném `RuntimeError` với thông báo **không chứa URL proxy hay mật khẩu** (chỉ loại lỗi, ví dụ `"Proxy connection failed (ProxyError)"`).
- Đây là lưu lượng không phải TikTok duy nhất cố ý đi qua proxy, vì mục đích của nó là đo đường ra của proxy. D5 không áp cho nút này.
- `Libs/account_manager_ui.py`: nút **Check IP** cạnh nút **Proxy…**, bật khi có dòng được chọn và không `busy`; được bấm cả khi tài khoản đang Running (chỉ đọc).
  - Chạy bằng `BackgroundTask(self, Work(net_proxy.check_exit_ip, account.get('net_proxy', '')), success, failure).start()` (mẫu `Libs/gui_tasks.py:29`), đặt `busy` trong lúc chạy để không bấm chồng.
  - Thành công: `self.say("<label>: exit IP <ip> via proxy <ip:port>")`, hoặc `"... exit IP <ip> (no proxy, direct)"` khi tài khoản không có proxy.
  - Thất bại: `self.say("<label>: IP check failed: <thông báo>")`.
- Giới hạn: nút chỉ kiểm tra đường HTTPS (cổng 443) qua proxy. Đường RTMP cổng 1935 dùng cùng proxy nhưng 3proxy có thể chặn cổng riêng; điều đó chỉ thấy khi live (T6).

### 3.7 Việc đi kèm

- `Libs/release_smoke.py:25`: thêm `net_proxy` và `rtmp_tunnel` vào danh sách module kiểm tra của bản build.
- `README.md`: mục ngắn hướng dẫn đặt proxy theo tài khoản, định dạng, D4, D5, D7, và các giới hạn ở mục 5.

## 4. Kiểm thử

Chạy: `.venv\Scripts\python scripts\run_tests.py <module...>`. Mọi test đều offline.

Công cụ dùng chung cho test: **proxy giả**, một server TCP trên `127.0.0.1` ghi lại dòng yêu cầu đầu tiên và header, rồi tùy cấu hình trả `503` hoặc trả `200` và bơm byte tới một đích nội bộ. Đặt trong `tests/gui_helpers.py` hoặc ngay trong file test.

1. `tests/test_net_proxy.py`:
   - `parse`: `1.2.3.4:8080` và `1.2.3.4:8080:u:p` hợp lệ; mật khẩu chứa `:` giữ nguyên; rỗng trả `''`; 3 phần, port ngoài khoảng, host chứa `@` đều `ValueError`, và thông báo lỗi không chứa mật khẩu đã nhập.
   - `to_url` mã hoá ký tự đặc biệt trong user/pass; `mask` không chứa user/pass.
   - `apply`: `text=None` dùng mặc định tiến trình; `text=''` không dùng proxy dù mặc định có.
2. `tests/test_accounts.py`: `net_proxy_for_cookies` trả đúng proxy của chủ cookie, `''` cho tài khoản không proxy, `None` cho đường dẫn lạ.
3. Kênh API (`tests/test_client_modes.py` hoặc file mới):
   - Bật `set_active` trỏ tới proxy giả trả 503, dùng `_new_http_session()` của cả bốn module gọi `https://example.invalid/`: proxy giả phải nhận `CONNECT example.invalid:443` kèm `Proxy-Authorization`, và lời gọi phải lỗi chứ không thành công bằng đường khác.
   - Chuỗi lỗi ném ra không chứa mật khẩu proxy.
   - `Stream` dựng với cookie của tài khoản A trong khi mặc định tiến trình là proxy của B: phiên dùng proxy của A.
4. `tests/test_live_chat.py`: connector giả nhận `proxy=<url>` khi `stream.proxy_url` có giá trị, và không nhận khóa `proxy` khi rỗng.
5. `tests/test_rtmp_tunnel.py`:
   - `push_target` với URL 2 đoạn, 3 đoạn, có/không port, `rtmp` và `rtmps`.
   - `open_upstream` với proxy giả trả 407 ném `OSError` không chứa mật khẩu.
   - `Tunnel` bơm byte hai chiều qua proxy giả tới một server echo nội bộ.
   - Tích hợp (bỏ qua nếu không tìm thấy ffmpeg): một ffmpeg làm máy chủ nhận (`-listen 1 -i rtmp://127.0.0.1:<p>/game/key -f null -`), một ffmpeg đẩy 2 giây `testsrc` qua `Tunnel` và proxy giả; máy chủ nhận phải thoát mã 0 và có khung hình. Đây là bằng chứng quy tắc `app`/`tcurl` khớp ffmpeg.
6. `tests/test_stream_agent.py`: tài khoản có `net_proxy` thì `env` của tiến trình con có `TTSKG_PUSH_PROXY` và dòng lệnh ghi log không chứa mật khẩu; tài khoản không proxy thì `env` không có biến này; nhánh ffmpeg trần với proxy ném lỗi.
7. `tests/test_account_manager_ui.py`: cột Proxy chỉ hiện `ip:port`; nhập sai không lưu; tài khoản Running thì nút Proxy… tắt nhưng Check IP vẫn bật; Check IP (với `check_exit_ip` được thay bằng hàm giả) hiện IP thành công và hiện lỗi không chứa mật khẩu.
7b. `tests/test_net_proxy.py`: `check_exit_ip` với proxy giả trả 503 ném `RuntimeError` không chứa mật khẩu; với `text=''` không dùng proxy (kiểm bằng session giả hoặc patch `requests.Session`).
8. Nghiệm thu thực tế do Sir làm (T6): live thử bằng tài khoản phụ có proxy, xem log 3proxy trên NAS thấy cả ba loại kết nối (cổng 443 cho API/chat, cổng RTMP cho video), rồi tắt 3proxy giữa chừng để xác nhận app báo lỗi và không có kết nối nào tới TikTok từ IP nhà.

## 5. Rủi ro và giới hạn

- **Chưa kiểm chứng với TikTok thật.** Việc máy chủ nhận video của TikTok chấp nhận luồng đi qua đường hầm chỉ xác nhận được ở T6. Nếu bị từ chối, nghi vấn đầu tiên là `tcurl` hoặc TLS của `rtmps`.
- **Liên kết mở bằng trình duyệt của Sir** (ví dụ trang kháng nghị chính thức) đi bằng mạng của trình duyệt, không qua proxy của tài khoản. Ngoài phạm vi.
- **Đăng nhập bằng trình duyệt đi IP nhà.** Chỉ `prepare_login` qua proxy; trang đăng nhập TikTok mở bằng `webbrowser.open` nên phần nhập tài khoản và cấp `sessionid` đi bằng mạng của trình duyệt. Muốn tách cả bước này thì Sir cần cấu hình proxy cho trình duyệt riêng.
- **Ảnh emote** trong bảng quà/viewer tải bằng `QNetworkAccessManager` từ `*.tiktokcdn.com`, đi thẳng, không kèm cookie. Chấp nhận.
- **Hai tài khoản trỏ cùng một file cookie** mà proxy khác nhau thì `net_proxy_for_cookies` ném `AccountStoreError` và `Stream` không dựng được (fail-closed, tránh trường hợp tài khoản có proxy đi thẳng vì tài khoản không proxy đứng trước trong registry). Proxy giống nhau thì chạy bình thường.
- **Mật khẩu proxy lưu dạng đọc được** trong registry tài khoản, cùng mức với cookie đang lưu cạnh đó.
- **Check IP gọi `api.ipify.org`**, một dịch vụ bên ngoài; request chỉ chứa IP nguồn, không chứa dữ liệu tài khoản.
- **Proxy theo tài khoản, không theo luồng.** Dual Layout (hai luồng video của một tài khoản) dùng chung một proxy; mỗi luồng một đường hầm riêng.
- **OBS nối vào `127.0.0.1` như cũ.** Không đổi cách cấu hình OBS.
- **RapidAPI vẫn thấy IP nhà** (D5). RapidAPI nhận `uid`, `device_id`, `room_id` để ký khung hình; đây là bên thứ ba, không phải TikTok.
