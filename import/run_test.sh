# Create the venv
python -m venv .venv
# Activate the virtual env
source .venv/bin/activate
# Install the requirements.txt
pip install -r ../requirements.txt
# Run the test driver
python tests/etl_testing.py
