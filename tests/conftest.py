import os

os.environ["ECM_RATES_AUTO"] = "0"  # no network in tests: the rates are not downloaded in the background
