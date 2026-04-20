import unittest

import pandas as pd

from utils.tools import successful_patch_records


class SuccessfulPatchRecordsTests(unittest.TestCase):
    def test_keeps_only_200_responses_and_drops_response_code(self):
        records = pd.DataFrame(
            [
                {"remoteId": "a", "response_code": 200, "value": 1},
                {"remoteId": "b", "response_code": 500, "value": 2},
                {"remoteId": "c", "response_code": None, "value": 3},
            ]
        )

        result = successful_patch_records(records)

        self.assertEqual(result.to_dict("records"), [{"remoteId": "a", "value": 1}])
        self.assertNotIn("response_code", result.columns)

    def test_missing_response_code_returns_empty_batch(self):
        records = pd.DataFrame([{"remoteId": "a", "value": 1}])

        result = successful_patch_records(records)

        self.assertTrue(result.empty)
        self.assertEqual(list(result.columns), ["remoteId", "value"])


if __name__ == "__main__":
    unittest.main()
