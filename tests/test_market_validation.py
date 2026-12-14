import unittest

from main import validate_price_changes
from tokens import TOKENS


class PriceValidationTests(unittest.TestCase):
    def make_market(self, pyth_price):
        return {
            symbol: {"price": pyth_price if symbol == "PYTH" else 0.01}
            for symbol in TOKENS
        }

    def test_rejects_extreme_price_outlier_even_if_last_sample_is_corrupt(self):
        normal_history = [
            {"timestamp": index, "price": 0.042 + index * 0.0001}
            for index in range(9)
        ]
        normal_history.append({"timestamp": 10, "price": 209.4})
        storage = {"PYTH": {"price_history": normal_history}}

        with self.assertRaisesRegex(RuntimeError, "PYTH.*odrzucono podejrzany"):
            validate_price_changes(self.make_market(209.4), storage)

    def test_accepts_normal_price_movement(self):
        storage = {
            "PYTH": {
                "price_history": [
                    {"timestamp": index, "price": 0.042}
                    for index in range(10)
                ]
            }
        }

        validate_price_changes(self.make_market(0.045), storage)

    def test_skips_validation_when_no_history_exists(self):
        validate_price_changes(self.make_market(209.4), {})


if __name__ == "__main__":
    unittest.main()
