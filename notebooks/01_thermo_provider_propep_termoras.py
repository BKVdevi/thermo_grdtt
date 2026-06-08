#!/usr/bin/env python3
"""Script version of notebooks/01_thermo_provider_propep_termoras.ipynb."""
from pathlib import Path
import sys
import json
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.thermo_provider import (  # noqa: E402
    ThermoInput,
    AutoThermoProvider,
    TermorasProvider,
    CProPEPProvider,
    PyProPEPProvider,
    RocketCEAProvider,
    ReferenceTableProvider,
    load_thermo_db,
    alpha_to_of,
)

AUTO_INSTALL_PROPEP = True
DB = load_thermo_db(ROOT / "data" / "thermo_components.yaml")
OUT = ROOT / "output"
OUT.mkdir(exist_ok=True)

case = ThermoInput(fuel="HDPE", oxidizer="GOX", alpha=0.55, pc_pa=3.0e6, pe_pa=101330.0)
print("Resolved O/F =", alpha_to_of(case.fuel, case.oxidizer, case.alpha, DB))

cpropep = CProPEPProvider(DB)
if AUTO_INSTALL_PROPEP and not cpropep.available():
    try:
        from tools.install_propep import install
        cpropep = CProPEPProvider(DB, bin_path=install(yes=True))
    except Exception as exc:
        print("[WARN] CPROPEP auto-install failed:", exc)

rows = []
errors = {}
for provider in [TermorasProvider(DB), cpropep, PyProPEPProvider(DB), RocketCEAProvider(DB), ReferenceTableProvider(DB)]:
    try:
        if not provider.available():
            errors[provider.name] = "unavailable"
            continue
        result = provider.run(case)
        rows.append(result.to_dict())
        print("OK", provider.name)
    except Exception as exc:
        errors[provider.name] = str(exc)
        print("FAIL", provider.name, exc)

if not rows:
    rows.append(AutoThermoProvider(DB).run(case).to_dict())

df = pd.DataFrame(rows)
cols = ["provider", "fuel", "oxidizer", "alpha", "of", "T_c_K", "gamma", "molar_mass_kg_mol", "R_specific_J_kgK", "cstar_m_s", "Isp_s", "We_m_s", "eps"]
show = df[[c for c in cols if c in df.columns]]
show.to_csv(OUT / "thermo_results.csv", index=False)
(OUT / "thermo_results.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
print(show)
print("Errors:", errors)
