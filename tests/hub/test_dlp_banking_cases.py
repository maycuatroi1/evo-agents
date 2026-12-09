from __future__ import annotations

import pytest

from evo_agents.hub import dlp

ALL = dlp.Policy("redact", dlp.KINDS)
BLOCK = dlp.Policy("block", dlp.KINDS)

CASES = [
    ("Khách chuyển khoản từ số tài khoản 1903 4567 8901 23 hôm qua", "account_number", "1903 4567 8901 23"),
    ("khach chuyen tu so tai khoan 19034567890123 hom qua", "account_number", "19034567890123"),
    ("STK: 0011-0045-6789 của chị Lan", "account_number", "0011-0045-6789"),
    ("Vui lòng ghi STK 102 345 678 910 vào phiếu", "account_number", "102 345 678 910"),
    ("tai khoan 123456789012 dang bi khoa", "account_number", "123456789012"),
    ("Tài khoản: 0491000123456 mở tại chi nhánh", "account_number", "0491000123456"),
    ("account no. 7012-3456-7890 for the refund", "account_number", "7012-3456-7890"),
    ("a/c 88001234567 nhận lương", "account_number", "88001234567"),
    ("Số thẻ 4111 1111 1111 1111 hết hạn 12/27", "card_number", "4111 1111 1111 1111"),
    ("so the 4111111111111111 bi nuot tai ATM", "card_number", "4111111111111111"),
    ("Thẻ ghi nợ nội địa 9704 0000 0000 0018 của khách", "card_number", "9704 0000 0000 0018"),
    ("the tin dung 5555-5555-5555-4444 can mo khoa", "card_number", "5555-5555-5555-4444"),
    ("Thẻ Amex 3782 822463 10005 bị từ chối", "card_number", "3782 822463 10005"),
    ("khach doc so the 5105105105105100 qua dien thoai", "card_number", "5105105105105100"),
    ("Thẻ 6011 1111 1111 1117 phát hành lại", "card_number", "6011 1111 1111 1117"),
    ("card 4012888888881881 declined twice", "card_number", "4012888888881881"),
    ("Mã CIF 004512783 thuộc khách hàng ưu tiên", "cif", "004512783"),
    ("ma CIF: 12345678 cua khach doanh nghiep", "cif", "12345678"),
    ("CIF#9988776655 cần cập nhật địa chỉ", "cif", "9988776655"),
    ("cif-000123456789 da xac thuc eKYC", "cif", "000123456789"),
    ("khách hàng có CIF 7654321 mở thêm sổ tiết kiệm", "cif", "7654321"),
    ("CCCD 079203001234 cấp ngày 01/02/2021", "national_id", "079203001234"),
    ("so CCCD: 001099012345 cua nguoi bao lanh", "national_id", "001099012345"),
    ("Căn cước 036185000123 hết hạn năm sau", "national_id", "036185000123"),
    ("CMND 123456789 đã thu hồi", "national_id", "123456789"),
    ("cmnd so 285123456 cap tai Binh Phuoc", "national_id", "285123456"),
    ("Giấy tờ: 048301002345, bản photo công chứng", "national_id", "048301002345"),
    ("người vay mang CCCD 092190005678 tới quầy", "national_id", "092190005678"),
    ("Số hợp đồng HĐTD-2024/00123 ký ngày 3/5", "contract_number", "HĐTD-2024/00123"),
    ("so hop dong HDTD-2024/00123 da tat toan", "contract_number", "HDTD-2024/00123"),
    ("Theo hợp đồng tín dụng số 0158/2024/HĐTD-CN1", "contract_number", "0158/2024/HĐTD-CN1"),
    ("hop dong vay so 7781234 qua han 30 ngay", "contract_number", "7781234"),
    ("Đính kèm 15/2024/HĐBL phát hành cho nhà thầu", "contract_number", "15/2024/HĐBL"),
    ("HĐ số: TC-2023-004512 cần gia hạn", "contract_number", "TC-2023-004512"),
    ("contract no. LN-778812 signed by the borrower", "contract_number", "LN-778812"),
    ("hợp đồng thế chấp số 2023/TC/00991 đã giải chấp", "contract_number", "2023/TC/00991"),
    ("Gọi khách theo số 0912 345 678 trước 5 giờ", "customer_phone", "0912 345 678"),
    ("sdt khach 0987654321 khong nghe may", "customer_phone", "0987654321"),
    ("Số điện thoại: +84 912.345.678 (Zalo)", "customer_phone", "+84 912.345.678"),
    ("lien he +84-938-123-456 de doi chieu", "customer_phone", "+84-938-123-456"),
    ("Điện thoại bàn (028) 3822 1234 của văn phòng khách", "customer_phone", "(028) 3822 1234"),
    ("dt co dinh 024.3826.1234 goi gio hanh chinh", "customer_phone", "024.3826.1234"),
    ("SĐT 0356-789-012 nhận OTP", "customer_phone", "0356-789-012"),
    ("khach de lai so 84 765 432 109 cho tong dai", "customer_phone", "84 765 432 109"),
    ("Hotline riêng của khách: 0236 3812 345", "customer_phone", "0236 3812 345"),
    ("so dien thoai +84 (0) 912 345 678 tren ho so", "customer_phone", "912 345 678"),
    ("Khách CIF 004512783, STK 19034567890123 hỏi về thẻ 4111 1111 1111 1111", "card_number", "4111 1111 1111 1111"),
    ("khach CCCD 079203001234 goi tu 0912345678 ve hop dong so HD-88123", "contract_number", "HD-88123"),
    ("Chủ thẻ 5555 5555 5555 4444, SĐT 0912 345 678", "customer_phone", "0912 345 678"),
    ("so tai khoan 0011 0045 6789 cua chu the 4012 8888 8888 1881", "account_number", "0011 0045 6789"),
]


def test_the_set_holds_fifty_cases_of_every_kind():
    assert len(CASES) == 50
    assert {kind for _, kind, _ in CASES} >= {
        "account_number",
        "card_number",
        "cif",
        "national_id",
        "contract_number",
        "customer_phone",
    }


@pytest.mark.parametrize(("text", "kind", "secret"), CASES)
def test_every_case_is_redacted_or_blocked_with_every_kind_on(text, kind, secret):
    redacted = dlp.apply(ALL, text)
    assert redacted.counts[kind] >= 1, redacted.counts
    assert secret not in redacted.text and f"[REDACTED:{kind}]" in redacted.text
    assert dlp.apply(BLOCK, text).blocked


@pytest.mark.parametrize(("text", "kind", "secret"), CASES)
def test_off_counts_every_case_and_leaves_the_text(text, kind, secret):
    seen = dlp.apply(dlp.Policy("off", dlp.KINDS), text)
    assert seen.text == text and not seen.blocked and seen.counts[kind] >= 1


@pytest.mark.parametrize(
    "text",
    [
        "the card 4111 1111 1111 1112 fails the Luhn check",
        "HD 1080p video, ký hợp đồng 2024",
        "released in 2026, served on port 8080",
        "the run 123456789012345678901234 failed",
        "1.250.000 lượt xem trong 12 giờ",
    ],
)
def test_the_new_kinds_leave_other_numbers_alone(text):
    assert dlp.apply(ALL, text).counts.keys().isdisjoint({"card_number", "contract_number", "customer_phone"})


def test_a_policy_of_the_default_kinds_finds_none_of_the_new_ones():
    text = "thẻ 4111 1111 1111 1111, hợp đồng số HĐTD-2024/00123, gọi 0912 345 678"
    assert dlp.apply(dlp.Policy("redact"), text).counts == {}
    assert dlp.Policy().kinds == dlp.DEFAULT_KINDS
