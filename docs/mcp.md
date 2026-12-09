# Trợ lý AI ngoài dùng tri thức qua MCP

Mỗi tổ chức có một máy chủ MCP (Streamable HTTP) trên subdomain của chính mình:

```
https://<tổ-chức>.<tên-miền-gốc>/mcp
```

Trợ lý AI (Claude Desktop, ChatGPT, Copilot Studio hoặc bất kỳ client MCP nào hỗ trợ OAuth) kết nối bằng OAuth 2.1 đúng theo đặc tả MCP: metadata của tài nguyên được bảo vệ (RFC 9728), metadata của máy chủ ủy quyền (RFC 8414), đăng ký client động (RFC 7591) và PKCE S256. Client không cần client secret, và không ai phải tạo client ID bằng tay.

Người dùng đăng nhập bằng chính cách đăng nhập của tổ chức (email và mật khẩu, Google, SSO của công ty), rồi bấm **Cho phép** trên màn hình đồng ý. Từ đó trợ lý đọc tri thức dưới danh nghĩa người đó: chỉ các không gian thương hiệu họ là thành viên, và đồ thị tri thức qua phiên hub của chính họ.

## Bốn công cụ

| Công cụ | Làm gì |
| --- | --- |
| `ask_knowledge` | Hỏi kho tri thức (đồ thị trên hub) và nhận các đoạn trả lời kèm nguồn: id của nút, loại, đường dẫn tài liệu nếu có. |
| `check_content` | Kiểm tra một đoạn nội dung theo brand brain (từ cấm, tiêu chuẩn lãnh đạo) và các quy tắc thương hiệu đang hiệu lực. Không lưu gì. |
| `find_assets` | Tìm tài sản đã duyệt (đã tải lên xong, có quyền sử dụng và còn hạn), lọc theo tên, tag, kênh. Mỗi tài sản kèm liên kết tải có chữ ký, hết hạn sau 10 phút. |
| `find_templates` | Tìm mẫu prompt P.O.P đã duyệt và còn trong thời hạn, dùng nhiều nhất trước, kèm prompt đã ghép. |

## Quản trị: Truy cập, tab "Trợ lý AI (MCP)"

Quản trị viên workspace mở **Truy cập**, tab **Trợ lý AI (MCP)**:

- **Địa chỉ máy chủ MCP**: địa chỉ để dán vào trợ lý.
- **Công cụ được mở**: bỏ chọn một công cụ thì nó biến khỏi danh sách công cụ và mọi lần gọi nó bị từ chối, từ lần gọi tiếp theo.
- **Mức dữ liệu cao nhất**: "Chỉ công khai" hoặc "Công khai và nội bộ". Dữ liệu mức khách hàng và mức mật **không bao giờ** được trả về, dù cấu hình thế nào. Một nút đồ thị không có nhãn, hoặc có nhãn mà ứng dụng không biết, cũng bị giữ lại. Brand brain, quy tắc, tài sản và mẫu P.O.P là dữ liệu nội bộ, nên ở mức "Chỉ công khai" các công cụ tương ứng trả lời là bị đóng.
- **Kết nối**: mỗi kết nối (người, trợ lý, lúc kết nối, lần gọi cuối). **Thu hồi** dừng một kết nối; **Thu hồi mọi kết nối của người này** dừng tất cả kết nối của người đó. Cả hai có hiệu lực ngay từ lần gọi tiếp theo, vì mỗi lần gọi đều kiểm tra lại token, kết nối và trạng thái của người dùng. Người bị vô hiệu hóa trong workspace cũng mất mọi kết nối ngay lập tức.

Mọi lần gọi công cụ, mọi kết nối mới, mọi lần thu hồi và mọi thay đổi cấu hình đều được ghi vào **Nhật ký** (nhóm "Trợ lý AI (MCP)"), kèm công cụ, kết nối, không gian và số kết quả bị giữ lại.

Văn bản lấy từ đồ thị và từ thư viện P.O.P còn đi qua chính sách DLP của dự án hub (khi có): bị chặn thì không trả về, bị che thì trả về bản đã che.

## Thêm máy chủ vào Claude Desktop

1. Mở **Settings**, chọn **Connectors**, rồi **Add custom connector**. Với gói Team hoặc Enterprise, chủ sở hữu tổ chức thêm connector trong **Admin settings**, **Connectors**, sau đó từng người bấm **Connect**.
2. Đặt tên (ví dụ "Creative Workspace") và dán địa chỉ máy chủ MCP. Để trống phần OAuth Client ID và Secret: máy chủ hỗ trợ đăng ký client động.
3. Bấm **Connect**. Trình duyệt mở trang đăng nhập của tổ chức; đăng nhập, rồi bấm **Cho phép**.
4. Trong cuộc trò chuyện, bật connector ở menu công cụ. Hỏi chẳng hạn: "Kiểm tra đoạn caption này theo thương hiệu Lumen".

## Thêm máy chủ vào ChatGPT

1. Mở **Settings**, **Apps & Connectors**, **Advanced settings**, bật **Developer mode**. Với ChatGPT Business, Enterprise hoặc Edu, quản trị viên workspace phải cho phép connector tùy chỉnh trước.
2. Quay lại **Apps & Connectors**, chọn **Create** (thêm connector mới).
3. Đặt tên, dán địa chỉ máy chủ MCP vào **MCP Server URL**, chọn **Authentication: OAuth**, đánh dấu tin cậy ứng dụng, rồi **Create**.
4. ChatGPT mở trang đăng nhập của tổ chức; đăng nhập và bấm **Cho phép**.
5. Trong cuộc trò chuyện, chọn connector trong menu **+** (Developer mode) rồi đặt câu hỏi.

## Thêm máy chủ vào Copilot Studio

1. Mở agent trong Copilot Studio, vào **Tools**, **Add a tool**, **New tool**, chọn **Model Context Protocol**.
2. Điền **Server name**, **Server description** (mô tả giúp agent biết khi nào gọi) và **Server URL** là địa chỉ máy chủ MCP.
3. Ở **Authentication** chọn **OAuth 2.0**, kiểu **Dynamic discovery**: Copilot Studio tự đọc metadata và tự đăng ký client.
4. Bấm **Create**, rồi **Create a new connection** và đăng nhập bằng tài khoản của tổ chức, bấm **Cho phép**.
5. **Add to agent**. Các công cụ được mở hiện trong danh sách công cụ của agent.

## Chi tiết kỹ thuật

| Mục | Giá trị |
| --- | --- |
| Endpoint MCP | `POST /mcp` (JSON, không dùng phiên; `GET` và `DELETE` trả 405) |
| Metadata tài nguyên | `/.well-known/oauth-protected-resource/mcp` và `/.well-known/oauth-protected-resource` |
| Metadata máy chủ ủy quyền | `/.well-known/oauth-authorization-server` |
| Đăng ký client | `POST /api/mcp/oauth/register` (chỉ client công khai, `token_endpoint_auth_method: none`) |
| Ủy quyền | `GET /api/mcp/oauth/authorize` (chỉ `response_type=code`, PKCE `S256` bắt buộc, `redirect_uri` phải khớp chính xác) |
| Token | `POST /api/mcp/oauth/token` (`authorization_code`, `refresh_token`) |
| Thu hồi | `POST /api/mcp/oauth/revoke` (RFC 7009) |
| Thời hạn | access token 1 giờ, refresh token 30 ngày và đổi mới mỗi lần dùng, mã ủy quyền 5 phút và chỉ dùng một lần, liên kết tải 10 phút |

Redirect URI được chấp nhận: `https`, `http` chỉ tới máy cục bộ (`localhost`, `127.0.0.1`, `[::1]`), hoặc scheme riêng của ứng dụng native. Token chỉ được lưu dưới dạng băm SHA-256; phiên hub của mỗi kết nối được niêm phong bằng khóa của tổ chức.

Máy chủ phải truy cập được qua HTTPS công khai thì ChatGPT, Claude và Copilot Studio (chạy trên đám mây) mới kết nối được.
