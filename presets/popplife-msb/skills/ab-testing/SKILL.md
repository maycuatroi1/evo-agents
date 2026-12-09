---
name: ab-testing
description: "Dùng khi cần lên kế hoạch hoặc đọc kết quả thử nghiệm A/B. Chốt giả thuyết, cỡ mẫu, thời gian chạy và tiêu chí dừng trước khi bắt đầu."
metadata:
  version: 1.0.0
  category: strategy
---

# Thiết kế thử nghiệm A/B

Bản Việt hoá từ kỹ năng `ab-testing` của marketingskills (giấy phép MIT, xem LICENSE), chỉnh theo bộ não thương hiệu và quy định quảng cáo ngân hàng. Bản nháp để Popplife duyệt lúc nghiệm thu.

## Khi nào dùng

Cần thử nghiệm hai phương án trên trang, email hoặc quảng cáo.

## Trước khi bắt đầu

Đọc `references/workspace-rules.md` trước, rồi `.agents/product-marketing.md` và `.agents/brand.md`. Chỉ hỏi điều tài liệu chưa nói. Sản phẩm, lãi suất và phí lấy từ bản yêu cầu và bộ não thương hiệu, không tự suy ra.

## Cách làm

1. Viết giả thuyết và chỉ số chính, một chỉ số bảo vệ.
2. Tính cỡ mẫu theo mức thay đổi nhỏ nhất đáng quan tâm.
3. Chạy tối thiểu hai chu kỳ tuần; không dừng sớm vì kết quả đẹp.
4. Chia ngẫu nhiên; không đổi biến thể giữa chừng.
5. Ghi kết luận, bài học và quyết định, kể cả khi không có khác biệt.

## Đầu ra

- Phiếu thử nghiệm.
- Báo cáo kết quả có khoảng tin cậy.

## Quy định quảng cáo ngân hàng

- Điều kiện của mọi mức lãi suất, phí và quyền lợi đi ngay cạnh con số: kỳ hạn, mức tối thiểu, đối tượng áp dụng.
- Không hứa lợi nhuận, không hứa duyệt vay hay mở thẻ, không dùng so sánh nhất; kết quả phụ thuộc từng khách hàng.
- Không tạo áp lực thời gian hay khan hiếm khi văn bản chương trình không có.
- Không so sánh với đối thủ có tên nếu không có nguồn công khai có ngày (Luật Cạnh tranh 2018, Luật Quảng cáo 2012).
- Không hỏi hay lặp lại số tài khoản, số thẻ, mã bảo mật của khách; ví dụ dùng chỗ giữ chỗ như [SỐ TÀI KHOẢN].
- Số liệu chưa có nguồn viết thành chỗ giữ chỗ như [LÃI SUẤT]; không tự điền.

## Không làm

- Dừng khi thấy khác biệt lần đầu.
- Đọc kết quả của nhiều chỉ số rồi chọn chỉ số thắng.
