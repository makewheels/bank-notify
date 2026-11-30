import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from bank_notify import parser


class ParseTest(unittest.TestCase):
    def test_expense(self):
        t = parser.parse("您账户8888于1月2日17:27在支付宝-某某科技有限公司快捷支付12.34元，余额5000.10")
        self.assertEqual(t.direction, "支出")
        self.assertEqual(t.kind, "快捷支付")
        self.assertAlmostEqual(t.amount, 12.34)
        self.assertAlmostEqual(t.balance, 5000.10)
        self.assertEqual(t.card_tail, "8888")
        self.assertEqual(t.counterparty, "支付宝-某某科技有限公司")
        self.assertTrue(t.when.endswith("17:27"))

    def test_income_and_thousands(self):
        t = parser.parse("您账户8888于1月2日09:12在某某有限公司工资收入5,000.00元，余额10,012.44")
        self.assertEqual(t.direction, "收入")
        self.assertAlmostEqual(t.amount, 5000.0)
        self.assertAlmostEqual(t.balance, 10012.44)
        self.assertEqual(t.counterparty, "某某有限公司")

    def test_transfer_out(self):
        t = parser.parse("您账户8888于1月2日10:05向李四转账1,200.00元，余额8812.44")
        self.assertEqual(t.direction, "支出")
        self.assertEqual(t.counterparty, "李四")

    def test_refund_from_third_party_channel_is_income(self):
        # 「支付宝」是渠道名，不能被当成支出动词（真实踩过的坑）
        t = parser.parse("您账户8888于1月2日10:19在支付宝-某某商贸有限公司退款211.00元，余额14002.93")
        self.assertEqual(t.direction, "收入")
        self.assertEqual(t.kind, "退款")
        self.assertEqual(t.counterparty, "支付宝-某某商贸有限公司")

    def test_income_with_memo_counterparty(self):
        # 新版文案：对手方在「备注」里，动词是「收款」
        t = parser.parse("您账户8888于1月2日12:53收款0.15元，余额14003.08，备注：财付通-某某支付科技有限公司-微信营…")
        self.assertEqual(t.direction, "收入")
        self.assertEqual(t.kind, "收款")
        self.assertAlmostEqual(t.amount, 0.15)
        self.assertAlmostEqual(t.balance, 14003.08)
        self.assertEqual(t.counterparty, "财付通-某某支付科技有限公司-微信营")

    def test_unrecognized(self):
        self.assertIsNone(parser.parse("尊敬的客户：您好！附件是您申请的电子版交易流水"))


if __name__ == "__main__":
    unittest.main()
