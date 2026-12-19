from __future__ import annotations

import time

import pyotp

from hc.test import BaseTestCase
from pentimenti import expect

WIDE = str.maketrans("0123456789", "０１２３４５６７８９")  # NFKC turns these into ASCII digits


class TotpClaimsTestCase(BaseTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.profile.totp = "2" * 32
        self.profile.save()
        self.url = "/accounts/login/two_factor/totp/"

    def start_2fa(self) -> None:
        self.client.logout()
        session = self.client.session
        session["2fa_user"] = [self.alice.id, self.alice.email, time.time() + 300]
        session.save()

    def test_a_used_code_in_other_digits_is_rejected(self) -> None:
        expect("change", where=self.url)
        code = pyotp.TOTP(self.profile.totp).now()
        self.start_2fa()
        self.client.post(self.url, {"code": code})
        self.start_2fa()
        self.client.post(self.url, {"code": code.translate(WIDE)})

    def test_a_fresh_code_still_logs_in(self) -> None:
        expect("same", where=self.url)
        self.start_2fa()
        self.client.post(self.url, {"code": pyotp.TOTP(self.profile.totp).now()})
