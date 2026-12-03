# Kịch bản demo Creative Workspace

Môi trường: https://demo.creative-demo.omelet.tech

Hai không gian thương hiệu dùng trong demo:

- `msb`: Marcom Ngân hàng (preset `popplife-msb`, nội dung thật của MSB).
- `thien-lam-land`: Marcom BĐS (preset `real-estate-sample`, chủ đầu tư giả lập).

Mỗi phần dưới đây có nhãn:

- **thật**: chạy trực tiếp trên môi trường demo, dữ liệu trên màn hình do hệ thống sinh ra.
- **dự phòng**: chạy thật nhưng đi đường vòng so với thiết kế, lý do ghi ngay bên cạnh.
- **cần khóa thêm**: chưa chạy được vì thiếu khóa API hoặc model của nhà cung cấp.

## Tài khoản theo vai trò

Đăng nhập qua Dex tại https://demo.creative-demo.omelet.tech (nút "Đăng nhập"). Mật khẩu không ghi ở đây: chúng nằm trong biến môi trường của compose `creative-demo-sso` trên Dokploy.

| Vai trò | Tài khoản | Dùng để |
| --- | --- | --- |
| Quản trị không gian | `cd-admin@creative-demo.omelet.tech` | cấu hình không gian, chuỗi duyệt, phân quyền |
| Nhân viên marcom | `cd-member@creative-demo.omelet.tech` | tạo campaign, tải brief, nạp tri thức |
| Trưởng nhóm | `cd-teamlead@creative-demo.omelet.tech` | ghim nhận xét, yêu cầu sửa, duyệt cấp 1, xem DLP và review agent |
| Pháp chế | `cd-legal@creative-demo.omelet.tech` | duyệt cấp Pháp chế |
| Creative Director | `cd-director@creative-demo.omelet.tech` | duyệt tri thức, duyệt cấp 3 |
| CMO | `cd-cmo@creative-demo.omelet.tech` | duyệt cuối |

## Campaign mẫu

| Không gian | Loại | Campaign | Trạng thái |
| --- | --- | --- | --- |
| msb | Kế hoạch IMC | [2c753c8b](https://demo.creative-demo.omelet.tech/create/2c753c8b-16f3-4380-bd27-540c07529d54), [crew](https://demo.creative-demo.omelet.tech/crew/2c753c8b-16f3-4380-bd27-540c07529d54) | crew xong |
| msb | KV và social | [b4e782de](https://demo.creative-demo.omelet.tech/create/b4e782de-6365-4503-9b27-c0f7610af375), [crew](https://demo.creative-demo.omelet.tech/crew/b4e782de-6365-4503-9b27-c0f7610af375), [duyệt](https://demo.creative-demo.omelet.tech/create/b4e782de-6365-4503-9b27-c0f7610af375/approve), [thực thi](https://demo.creative-demo.omelet.tech/create/b4e782de-6365-4503-9b27-c0f7610af375/execute) | đã duyệt đủ 4 cấp |
| thien-lam-land | Kế hoạch IMC | [c6e2c2b7](https://demo.creative-demo.omelet.tech/create/c6e2c2b7-d850-46dd-9371-87b56089fc06), [crew](https://demo.creative-demo.omelet.tech/crew/c6e2c2b7-d850-46dd-9371-87b56089fc06) | crew xong |
| thien-lam-land | KV và social | [6c40d5c7](https://demo.creative-demo.omelet.tech/create/6c40d5c7-eba7-4eb7-b17a-1f821c3d3cdc), [crew](https://demo.creative-demo.omelet.tech/crew/6c40d5c7-eba7-4eb7-b17a-1f821c3d3cdc), [duyệt](https://demo.creative-demo.omelet.tech/create/6c40d5c7-eba7-4eb7-b17a-1f821c3d3cdc/approve), [thực thi](https://demo.creative-demo.omelet.tech/create/6c40d5c7-eba7-4eb7-b17a-1f821c3d3cdc/execute) | đã duyệt đủ 4 cấp |

Brief gốc nằm trong repo, ở `docs/demo-briefs/`. Mỗi brief được tải lên campaign dưới dạng tệp:

- `msb-the-tin-dung-gen-z.md`: ra mắt thẻ tín dụng cho người trẻ mới đi làm.
- `thien-lam-land-lam-vien-riverside.md`: mở bán giai đoạn 2 dự án Lam Viên Riverside.

## 1. Phần nào thật, phần nào cần phát triển, phần nào minh họa

Nói phần này đầu tiên, trong khoảng 2 phút, rồi mới mở màn hình.

**Thật:**

- Crew agent chạy trên hub evo-agents (project `plugin-sandbox`), dùng model `openai/gpt-6.1-sol`. Có thể mở từng task của crew trong màn hình `/crew/<id>`.
- Ảnh KV và social do connector Gemini Image (`imagen/gemini-2.5-flash-image`) sinh ra, mỗi ảnh khoảng 0,039 USD.
- DLP, review agent chấm 7 cổng đề xuất, chuỗi duyệt 4 cấp có Pháp chế.
- Vòng đời tri thức: nạp, sửa, duyệt, đặt hạn hiệu lực, hết hạn.
- Đăng nhập theo vai trò qua Dex, phân quyền theo vai trò trong từng không gian.

**Dự phòng:**

- Nguồn trong nghiên cứu IMC lấy từ tài liệu tri thức đã duyệt của không gian, không phải từ web trực tiếp. Task trên hub hiện chỉ có công cụ `kg_search` và `memory_write`, không có công cụ duyệt web. Pool worker có công cụ web (`agent-*-lead`) hiện chưa có node nào chạy. Vì vậy các nguồn thị trường được nạp trước thành tài liệu tri thức (`docs/demo-briefs/msb-nguon-thi-truong-the.md`, `docs/demo-briefs/thien-lam-land-nguon-thi-truong.md`), và crew tổng hợp lại, trích "Theo <đơn vị>".
- Connector ảnh của hai không gian và tuyến `visual.key_visual` được bật trực tiếp trong cơ sở dữ liệu demo. Màn hình [Connectors](https://demo.creative-demo.omelet.tech/connectors) đòi tài khoản quản trị hub, mà các tài khoản `cd-*` không có quyền này.

**Cần khóa thêm:**

- OpenAI `gptimage`: chưa có khóa API cho không gian demo.
- Adobe Firefly: chưa có khóa.
- Imagen 4 (`imagen-4.0-generate-001`): nhà cung cấp trả 404 với khóa hiện tại. Đang dùng Gemini 2.5 Flash Image thay thế.

**Giới hạn đã biết, nói trước để khách không bất ngờ:**

- IMC MSB có 3 nguồn trích dẫn, 5 trên 9 nhận định thị trường chưa gắn nguồn. IMC BĐS có 3 nguồn (Savills, CBRE, Cushman & Wakefield), 5 trên 8 nhận định chưa gắn nguồn, chưa có danh sách đối thủ và chưa có ngân sách.
- Ảnh social ra 896x1152, chưa đúng 4:5, cần cắt về 1080x1350 trước khi đăng.
- Khi crew giao nhiều task song song, hub đôi lúc trả lỗi 500. Bấm "Tiếp tục" (resume) trên màn hình crew là chạy lại được.
- Review agent ở campaign MSB chỉ đọc chữ, nên đánh trượt 6 trên 7 cổng. Trưởng nhóm đã đồng ý cổng business_goal và bác 6 cổng còn lại, có ghi lý do. Đây là cách làm có chủ đích: người duyệt có quyền bác kết luận của agent và lý do được lưu lại.

## 2. Hai use case: Marcom BĐS và Marcom Ngân hàng

Đăng nhập `cd-member`. Làm MSB trước, rồi Thiên Lam Land.

### 2a. Kế hoạch IMC (thật, nguồn là dự phòng)

1. Mở campaign IMC [MSB](https://demo.creative-demo.omelet.tech/create/2c753c8b-16f3-4380-bd27-540c07529d54), chạy theo SOP "Kế hoạch IMC".
2. Chỉ các phần: nghiên cứu thị trường có nguồn, đối thủ (VIB, VPBank, Techcombank), kênh, ngân sách, KPI, thông điệp chính.
3. Mở [crew](https://demo.creative-demo.omelet.tech/crew/2c753c8b-16f3-4380-bd27-540c07529d54) để thấy từng task agent đã chạy và chi phí.
4. Lặp lại với IMC [Thiên Lam Land](https://demo.creative-demo.omelet.tech/create/c6e2c2b7-d850-46dd-9371-87b56089fc06). Nói rõ campaign này chưa có đối thủ và ngân sách.

### 2b. Nội dung và định hướng thiết kế (thật)

1. Mở campaign nội dung [MSB](https://demo.creative-demo.omelet.tech/create/b4e782de-6365-4503-9b27-c0f7610af375). Brief là tệp tải lên, nghiên cứu được chép từ kế hoạch IMC.
2. Đi qua các bước: thấu cảm, chọn góc tiếp cận (chấm 30/35 trên 7 tiêu chí), thông điệp chính, design brief cho KV và social, copy, kiểm tra tuân thủ.
3. Mở [thực thi](https://demo.creative-demo.omelet.tech/create/b4e782de-6365-4503-9b27-c0f7610af375/execute) để xem ảnh KV 16:9 và social do Gemini Image sinh ra.
4. Lặp lại với [Thiên Lam Land](https://demo.creative-demo.omelet.tech/create/6c40d5c7-eba7-4eb7-b17a-1f821c3d3cdc).

## 3. Tri thức: nạp, cập nhật, duyệt, phân quyền, hết hạn (thật)

Màn hình: [Thư viện tri thức](https://demo.creative-demo.omelet.tech/library/brain), chọn không gian `msb`.

1. **Nạp**: `cd-member` đã tải "Nguồn thị trường thẻ tín dụng 2025" lên dưới dạng bản nháp rồi gửi duyệt.
2. **Phân quyền**: thử duyệt bằng `cd-member`, hệ thống từ chối. Chỉ Creative Director hoặc CMO được duyệt tri thức.
3. **Duyệt**: `cd-director` duyệt. Tài liệu bắt đầu đi vào prompt của crew.
4. **Cập nhật**: sửa nội dung, hệ thống tạo bản nháp mới thay thế bản cũ. Khi bản mới được duyệt, bản cũ tự chuyển sang hết hạn (đã bị thay thế). Trên màn hình có cả hai bản và trạng thái của từng bản.
5. **Hết hạn theo thời gian**: "Ưu đãi mùa hè 2025 (mẫu)" đã được duyệt với hiệu lực từ 2025-06-01 đến 2025-08-31. Quá hạn nên crew không còn đọc tài liệu này.
6. Bên `thien-lam-land` có tài liệu "Nguồn thị trường" đã duyệt, chính là nguồn mà IMC BĐS trích dẫn.

## 4. Brief Popplife: chạy, sửa theo góp ý, chuỗi duyệt tùy chỉnh (thật)

### 4a. Góp ý và sửa

1. Đăng nhập `cd-teamlead`, mở trang [duyệt MSB](https://demo.creative-demo.omelet.tech/create/b4e782de-6365-4503-9b27-c0f7610af375/approve).
2. Ở bản v4 (KV) và v5 (social) có 3 nhận xét được ghim thẳng lên ảnh.
3. Trưởng nhóm bấm "Yêu cầu sửa" kèm ghi chú. Crew nhận yêu cầu và làm lại visual-kv và visual-social, sinh ảnh mới ở v6 và v7.
4. Bản v8 và v9 giữ ảnh mới, rút gọn copy để qua cổng tiêu chuẩn của lãnh đạo (có câu bắt buộc, tối đa 120 từ).
5. DLP sạch, review agent đã chấm. Ở MSB, xem phần trưởng nhóm bác kết luận của agent và lý do đi kèm.

### 4b. Chuỗi duyệt tùy chỉnh

1. Đăng nhập `cd-admin`, mở [Thư viện tri thức](https://demo.creative-demo.omelet.tech/library/brain), phần cấu hình duyệt của không gian. Chuỗi hiện tại: Trưởng nhóm, Pháp chế (`cd-legal`), Creative Director, CMO. Mặc định chỉ có 3 cấp; cấp Pháp chế được thêm cho demo.
2. Mở lại trang duyệt: các cấp đã ký theo đúng thứ tự `cd-teamlead`, `cd-legal`, `cd-director`, `cd-cmo`. Campaign ở trạng thái "đã duyệt", crew chạy tiếp tới hết.
3. Làm tương tự với [Thiên Lam Land](https://demo.creative-demo.omelet.tech/create/6c40d5c7-eba7-4eb7-b17a-1f821c3d3cdc/approve).

## Màn hình phụ nếu khách hỏi

- [Connectors](https://demo.creative-demo.omelet.tech/connectors): connector nào đang bật, tuyến nào đang dùng.
- [Phân quyền](https://demo.creative-demo.omelet.tech/access): vai trò của từng tài khoản trong không gian.
- [Ngân sách](https://demo.creative-demo.omelet.tech/budgets): trần chi phí cho mỗi tuyến sinh ảnh.
- [Hàng duyệt](https://demo.creative-demo.omelet.tech/review): mọi bản đang chờ duyệt.
- [Flow](https://demo.creative-demo.omelet.tech/flow) và [Graph](https://demo.creative-demo.omelet.tech/graph): luồng làm việc và đồ thị tri thức.
- [Video](https://demo.creative-demo.omelet.tech/video): minh họa. Connector video (Veo) đã bật cho không gian nhưng chưa chạy campaign mẫu nào.
- [Dashboard](https://demo.creative-demo.omelet.tech/dashboard): tổng quan campaign và chi phí.
