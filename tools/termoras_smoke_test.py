#!/usr/bin/env python3
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.thermo_provider import TermorasProvider, ThermoInput, load_thermo_db  # noqa: E402

p = TermorasProvider(load_thermo_db())
print("TermoRAS binary:", p.bin_path)
print("Available:", p.available())
if p.available():
    r = p.run(ThermoInput())
    print(r.to_dict())
else:
    print("Put termoras executable near the project/notebook or export TERMORAS_BIN=/path/to/termoras")
