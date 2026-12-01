import os
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("puyapy")  # the compiler needs Python 3.12 or later

AVM_CALLER = Path(__file__).parent.parent / "helpers" / "avm_caller.py"


def test_avm_client_importable_from_contract(tmp_path: Path) -> None:
    subprocess.run(
        [sys.executable, "-m", "puyapy", str(AVM_CALLER), f"--out-dir={tmp_path}"],
        env=os.environ | {"VIRTUAL_ENV": sys.prefix},  # where puyapy finds algopy
        check=True,
    )
    assert (tmp_path / "AvmCaller.arc56.json").exists()
