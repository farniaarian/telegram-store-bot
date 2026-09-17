import re
from dataclasses import dataclass
from typing import Optional, Dict, Any


@dataclass
class ParsedBankSMS:
    is_deposit: bool
    amount_toman: int
    amount_rial: int
    bank_name: Optional[str]
    card_last4: Optional[str]
    account_number: Optional[str]
    reference_id: Optional[str]
    balance_toman: Optional[int]
    raw_text: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "is_deposit": self.is_deposit,
            "amount_toman": self.amount_toman,
            "amount_rial": self.amount_rial,
            "bank_name": self.bank_name,
            "card_last4": self.card_last4,
            "account_number": self.account_number,
            "reference_id": self.reference_id,
            "balance_toman": self.balance_toman,
            "raw_text": self.raw_text,
        }


class BankSMSParser:
    """
    Intelligent regex & token parser for SMS notifications from Iranian banks.
    Extracts deposit amount (converted to Tomans), destination card/account,
    tracking/reference code, and bank name.
    """

    # Persian & Arabic digit translation table to ASCII
    DIGIT_MAP = str.maketrans(
        {
            "۰": "0",
            "۱": "1",
            "۲": "2",
            "۳": "3",
            "۴": "4",
            "۵": "5",
            "۶": "6",
            "۷": "7",
            "۸": "8",
            "۹": "9",
            "٠": "0",
            "١": "1",
            "٢": "2",
            "٣": "3",
            "٤": "4",
            "٥": "5",
            "٦": "6",
            "٧": "7",
            "٨": "8",
            "٩": "9",
            "ك": "ک",
            "ي": "ی",
            "ئ": "ی",
            "ء": "",
        }
    )

    # Bank signatures map
    BANK_IDENTIFIERS = [
        ("بلوبانک", ["بلوبانک", "بلو بانک", "blubank", "بلو"]),
        ("بانک سامان", ["سامان", "saman"]),
        ("بانک ملی ایران", ["بانک ملی", "بانک ملي", "bmi", "ملی ایران", "ملي ايران"]),
        ("بانک ملت", ["بانک ملت", "mellat", "بانک‌ملت"]),
        ("بانک پاسارگاد", ["پاسارگاد", "pasargad", "bpi"]),
        ("بانک صادرات", ["صادرات", "bsi"]),
        ("بانک تجارت", ["تجارت", "tejarat"]),
        ("بانک سپه", ["سپه", "sepah", "انصار", "قوامین"]),
        ("بانک قرض‌الحسنه رسالت", ["رسالت", "resalat"]),
        ("بانک قرض‌الحسنه مهر ایران", ["مهر ایران", "مهرایران", "qmb"]),
        ("بانک کشاورزی", ["کشاورزی", "keshavarzi", "bki"]),
        ("بانک آینده", ["آینده", "بانک اینده", "ayandeh"]),
        ("بانک شهر", ["بانک شهر", "shahr"]),
        ("بانک پارسیان", ["پارسیان", "parsian"]),
        ("بانک رفاه کارگران", ["رفاه", "refah"]),
        ("بانک مسکن", ["مسکن", "maskan"]),
        ("بانک سینا", ["سینا", "sina"]),
        ("پست بانک", ["پست بانک", "post bank", "postbank"]),
        ("بانک اقتصاد نوین", ["اقتصاد نوین", "enbank"]),
        ("بانک گردشگری", ["گردشگری", "tourism"]),
    ]

    @classmethod
    def normalize_text(cls, text: str) -> str:
        """Normalize Persian/Arabic digits, commas, and zero-width spaces."""
        if not text:
            return ""
        norm = text.translate(cls.DIGIT_MAP)
        # Replace zero-width spaces, commas in numbers
        norm = norm.replace("\u200c", " ").replace("،", ",")
        # Replace commas between digits: "5,000,000" -> "5000000"
        norm = re.sub(r"(\d),(\d)", r"\1\2", norm)
        return norm.strip()

    @classmethod
    def is_deposit(cls, text: str) -> bool:
        """Check whether the SMS represents an incoming deposit/transfer, not a withdrawal or purchase."""
        t = cls.normalize_text(text)

        # Explicit debit keywords (if any of these exist without clear deposit context, reject)
        debit_patterns = [
            r"برداشت\b",
            r"خرید\b",
            r"بدهکار\b",
            r"کسر شد",
            r"خرید اینترنتی",
            r"شارژ\b",
            r"کارمزد\b",
            r"قبض\b",
            r"انتقال از کارت\b",
            r"کاهش موجودی",
        ]
        for pat in debit_patterns:
            if re.search(pat, t):
                # Check if it was "واریز" (e.g. sometimes "انتقال از ... واریز به")
                if not re.search(r"واریز\s*به|واریز\s*شد|واریز:", t):
                    return False

        # Positive deposit patterns
        deposit_patterns = [
            r"واریز\b",
            r"انتقال به\b",
            r"بستانکار\b",
            r"واریز پایا\b",
            r"واریز ساتنا\b",
            r"افزایش موجودی\b",
            r"دریافت شد\b",
            r"واریز شد\b",
            r"واریز:",
        ]
        for pat in deposit_patterns:
            if re.search(pat, t):
                return True

        return False

    @classmethod
    def identify_bank(cls, text: str, sender: str = "") -> Optional[str]:
        """Detect bank name from text content or sender ID."""
        combined = f"{sender} {text}".lower()
        for bank_name, aliases in cls.BANK_IDENTIFIERS:
            for alias in aliases:
                if alias.lower() in combined:
                    return bank_name
        return None

    @classmethod
    def extract_amount(cls, text: str) -> tuple[int, int]:
        """
        Extract transaction amount and return (amount_toman, amount_rial).
        Handles Rials and Tomans correctly.
        """
        t = cls.normalize_text(text)

        # 1. Check for explicit "تومان" (Toman)
        # e.g., "واریز 500037 تومان" or "مبلغ: 500037 تومان"
        toman_match = re.search(
            r"(?:مبلغ|واریز|انتقال|بستانکار|به مبلغ)?\s*[:\s]*\+?(\d+)\s*(?:تومان|تومانت|ت\b)",
            t,
        )
        if toman_match:
            amt = int(toman_match.group(1))
            return amt, amt * 10

        # 2. Check for explicit "ریال" (Rial)
        # e.g., "مبلغ: 5000370 ریال" or "واریز 5000370 ریال"
        rial_match = re.search(
            r"(?:مبلغ|واریز|انتقال|بستانکار|به مبلغ)?\s*[:\s]*\+?(\d+)\s*(?:ریال|IRR)",
            t,
        )
        if rial_match:
            amt_rial = int(rial_match.group(1))
            return amt_rial // 10, amt_rial

        # 3. Look for "مبلغ[: ]\+?(\d+)"
        gen_match = re.search(r"(?:مبلغ|واریز)[:\s]*\+?(\d+)", t)
        if gen_match:
            num = int(gen_match.group(1))
            # If the number has 6 or more digits and ends with 0, typical for Rial in Iranian banks
            if num >= 10000 and num % 10 == 0:
                return num // 10, num
            # Else treat as Toman if smaller
            return num, num * 10

        return 0, 0

    @classmethod
    def extract_card_or_account(cls, text: str) -> tuple[Optional[str], Optional[str]]:
        """Extract last 4 digits of destination card and account number if found."""
        t = cls.normalize_text(text)

        card_last4 = None
        account_num = None

        # Look for masked card numbers e.g. 603799******1234 or *1234 or کارت 1234
        card_match = re.search(r"(?:کارت|کارت:\s*|به کارت\s*)[^\d]*(\d{4,16})", t)
        if card_match:
            val = card_match.group(1)
            card_last4 = val[-4:]
        else:
            # Look for 6037... or asterisks e.g. ***1234 or *1234
            mask_match = re.search(r"\*{1,6}(\d{4})", t)
            if mask_match:
                card_last4 = mask_match.group(1)

        # Look for account number e.g. به حساب 123456789 or حساب: 123456789
        acc_match = re.search(r"(?:حساب|به حساب|به:\s*)[^\d]*(\d{6,14})", t)
        if acc_match:
            account_num = acc_match.group(1)

        return card_last4, account_num

    @classmethod
    def extract_reference_id(cls, text: str) -> Optional[str]:
        """Extract tracking code, reference number (RRN), or ارجاع / پیگیری."""
        t = cls.normalize_text(text)
        patterns = [
            r"(?:پیگیری|کد پیگیری|شماره پیگیری|شماره پیگیري|پیگیري)[:\s]*([a-zA-Z0-9]+)",
            r"(?:مرجع|کد مرجع|شماره مرجع)[:\s]*([a-zA-Z0-9]+)",
            r"(?:ارجاع|کد ارجاع|شماره ارجاع)[:\s]*([a-zA-Z0-9]+)",
            r"(?:رهگیری|کد رهگیری)[:\s]*([a-zA-Z0-9]+)",
            r"(?:RRN|Ref)[:\s]*([a-zA-Z0-9]+)",
        ]
        for pat in patterns:
            m = re.search(pat, t)
            if m:
                return m.group(1).strip()
        return None

    @classmethod
    def extract_balance(cls, text: str) -> Optional[int]:
        """Extract account remaining balance in Tomans if present."""
        t = cls.normalize_text(text)
        m = re.search(r"(?:موجودی|مانده)[:\s]*(\d+)\s*(ریال|تومان)?", t)
        if m:
            num = int(m.group(1))
            unit = m.group(2)
            if unit == "تومان":
                return num
            return num // 10
        return None

    @classmethod
    def parse(cls, text: str, sender: str = "") -> ParsedBankSMS:
        """Parse raw incoming SMS text and return structured ParsedBankSMS."""
        norm = cls.normalize_text(text)
        is_dep = cls.is_deposit(norm)
        toman, rial = cls.extract_amount(norm)
        bank = cls.identify_bank(norm, sender)
        card4, acc = cls.extract_card_or_account(norm)
        ref = cls.extract_reference_id(norm)
        bal = cls.extract_balance(norm)

        return ParsedBankSMS(
            is_deposit=is_dep and (toman > 0),
            amount_toman=toman,
            amount_rial=rial,
            bank_name=bank,
            card_last4=card4,
            account_number=acc,
            reference_id=ref,
            balance_toman=bal,
            raw_text=text,
        )
