# Folder structure for defining test cases:
#
# {integration}/test_cases/{case_name}/
#     input/
#         sync-output/
#         snapshots/
#     expected_output/
#         etl-output/
#         snapshots/

import unittest
import pandas as pd
from pandas.testing import assert_frame_equal
import os
import json
import glob
import logging
import shutil
from distutils.dir_util import copy_tree
import subprocess

logging.basicConfig(
    level=logging.DEBUG, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)

# Set the shopify integrations
INTEGRATIONS = ["shopify"]

# Get the test cases and organize them in the directory
TEST_CASES = {}

for i in INTEGRATIONS:
    for file in glob.glob(f"./{i}/test_cases/*"):
        filename = os.path.basename(file)
        TEST_CASES.update({filename: {"path": file, "integration": i}})

# Streams Available to test
# Identify streams using the first part of the url
STREAMS = {
    "products": "https://api.optiply.com/v1/products",  # Separating later in POST, PATCH, DELETE
    "orders": "https://api.optiply.com/v1/sellOrders",
    "suppliers": "https://api.optiply.com/v1/suppliers",
    "supplier_products": "https://api.optiply.com/v1/supplierProducts",
}


class EtlTester(unittest.TestCase):
    def test_etl(self):
        # Run each test case
        for case, v in TEST_CASES.items():
            logging.info(f"Running test case={case}")
            case_path = v["path"]
            integration = v["integration"]

            # folder's shortcuts
            output_dir = f"{case_path}/output"
            input_dir = f"{case_path}/input"
            expected_dir = f"{case_path}/expected_output"

            # check if the necessary folders exist, if don't skip this test_case
            for folder in [input_dir, expected_dir]:
                if not os.path.exists(folder):
                    logging.warning(
                        f"Test case {case} is missing required directories. Skipping..."
                    )
                    continue

            # 1. Delete output folder if it exists
            if os.path.exists(output_dir):
                shutil.rmtree(output_dir)

            # 2. Create output folder
            os.mkdir(output_dir)

            # 3. Copy the contents of `/input` -> `/output`
            copy_tree(input_dir, output_dir)
            # Create the etl-output folder automatically
            os.mkdir(f"{output_dir}/etl-output")

            # 4. Set the env vars required for the test
            env = {"ROOT_DIR": output_dir, "IS_TEST": "TRUE"}

            for key in env.keys():
                os.environ[key] = env[key]

            # 5. Run the etl in the output folder
            ETL_PATH = f"./{integration}/etl.py"
            logging.info(f"Running {ETL_PATH}")
            subprocess.call(["python3", ETL_PATH])

            # 6. Read the output and expected output
            df_expected = pd.read_csv(f"{expected_dir}/etl-output/test_output.csv")
            df_new = pd.read_csv(f"{output_dir}/etl-output/test_output.csv")

            # 7. Compare the outputs
            assert_frame_equal(df_new, df_expected, check_names=True)

        return None


if __name__ == "__main__":
    unittest.main()
