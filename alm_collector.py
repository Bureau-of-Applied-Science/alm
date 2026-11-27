#!/usr/bin/env python3
"""Entry point kept at this path on purpose: screens run `python3 ~/alm-collector/alm_collector.py stream ...`
over ssh, so the deployed path is part of the protocol (docs/spec/P1-package.md). The code is
alm/collector.py, deployed beside this file as the `alm` package."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from alm.collector import main  # noqa: E402

if __name__ == "__main__":
    main()
