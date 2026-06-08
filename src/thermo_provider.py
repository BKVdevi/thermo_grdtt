"""
ThermoProvider: единый Python-слой для термодинамических расчетов
TermoRAS / ProPEP(CPROPEP/pypropep) / RocketCEA / табличный fallback.

Цель модуля — не подменять верифицированные коды, а дать единый интерфейс:
    result = provider.run(ThermoInput(fuel="HDPE", oxidizer="GOX", alpha=0.55, ...))

TermoRAS: ожидается исполняемый файл рядом с проектом/ноутбуком или путь в TERMORAS_BIN.
ProPEP: для Linux используется CPROPEP; tools/install_propep.py скачивает/собирает его в external/cpropep.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any, Optional, Mapping
import json
import math
import os
import re
import shutil
import subprocess
import tempfile

import yaml

G0 = 9.80665
R_UNIVERSAL = 8.31446261815324  # J/(mol*K)
PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "thermo_components.yaml"
DEFAULT_TOOLS_CONFIG = PROJECT_ROOT / ".thermo_tools.json"

_ATOMIC_WEIGHTS = {
    "H": 1.00794,
    "C": 12.0107,
    "N": 14.0067,
    "O": 15.9994,
    "Cl": 35.453,
    "Al": 26.9815385,
    "K": 39.0983,
}


@dataclass(frozen=True)
class ThermoInput:
    fuel: str = "HDPE"
    oxidizer: str = "GOX"
    pc_pa: float = 3.0e6
    pe_pa: float = 101330.0
    of: Optional[float] = None
    alpha: Optional[float] = 0.55
    eps: Optional[float] = None
    frozen: bool = False

    def resolved_of(self, db: Mapping[str, Any]) -> float:
        if self.of is not None:
            return float(self.of)
        if self.alpha is None:
            raise ValueError("Нужно задать либо of, либо alpha")
        return alpha_to_of(self.fuel, self.oxidizer, float(self.alpha), db)


@dataclass
class ThermoResult:
    provider: str
    fuel: str
    oxidizer: str
    pc_pa: float
    pe_pa: float
    of: float
    alpha: Optional[float]
    T_c_K: Optional[float] = None
    gamma: Optional[float] = None
    molar_mass_kg_mol: Optional[float] = None
    R_specific_J_kgK: Optional[float] = None
    cstar_m_s: Optional[float] = None
    Isp_s: Optional[float] = None
    Isp_vac_s: Optional[float] = None
    We_m_s: Optional[float] = None
    eps: Optional[float] = None
    products: Optional[dict[str, float]] = None
    raw_text: str = ""
    meta: Optional[dict[str, Any]] = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def validate_minimum(self) -> None:
        if self.T_c_K is not None and not (500.0 < self.T_c_K < 6000.0):
            raise ValueError(f"Нефизичная температура T_c={self.T_c_K}")
        if self.gamma is not None and not (1.0 < self.gamma < 1.8):
            raise ValueError(f"Нефизичный показатель адиабаты gamma={self.gamma}")
        if self.molar_mass_kg_mol is not None and not (0.001 < self.molar_mass_kg_mol < 0.2):
            raise ValueError(f"Нефизичная молярная масса M={self.molar_mass_kg_mol}")
        if self.Isp_s is not None and not (10.0 < self.Isp_s < 600.0):
            raise ValueError(f"Нефизичный удельный импульс Isp={self.Isp_s}")


class ThermoProviderError(RuntimeError):
    pass


class BaseThermoProvider:
    name = "base"

    def __init__(self, db: Optional[Mapping[str, Any]] = None):
        self.db = db or load_thermo_db()

    def available(self) -> bool:
        return True

    def run(self, inp: ThermoInput) -> ThermoResult:
        raise NotImplementedError


# ── База и формулы ───────────────────────────────────────────────────────────

def load_thermo_db(path: Path | str = DEFAULT_DB_PATH) -> dict[str, Any]:
    path = Path(path)
    with path.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def parse_formula(formula: str) -> dict[str, float]:
    """Простой парсер C2H4, C3.85H4.85N0.43 и т.п.; скобки и '+' удаляются эвристически."""
    formula = formula.replace(" ", "")
    formula = formula.replace("(", "").replace(")n", "").replace(")", "")
    if "+" in formula:
        # Для смешанных описаний лучше использовать усредненную CxHyOz-карту в YAML.
        parts = formula.split("+")
        formula = parts[0]
    tokens = re.findall(r"([A-Z][a-z]?)([0-9]*\.?[0-9]*)", formula)
    if not tokens:
        raise ValueError(f"Не удалось разобрать формулу: {formula!r}")
    out: dict[str, float] = {}
    for element, num in tokens:
        out[element] = out.get(element, 0.0) + (float(num) if num else 1.0)
    return out


def molar_mass_g_mol(formula: str) -> float:
    comp = parse_formula(formula)
    try:
        return sum(_ATOMIC_WEIGHTS[e] * n for e, n in comp.items())
    except KeyError as exc:
        raise ValueError(f"Нет атомной массы для элемента {exc.args[0]!r} в формуле {formula}") from exc


def stoich_o2_moles_for_fuel(formula: str) -> float:
    comp = parse_formula(formula)
    c = comp.get("C", 0.0)
    h = comp.get("H", 0.0)
    o = comp.get("O", 0.0)
    # Галогены и азот здесь не учитывают побочные продукты, но для C/H/O/Cl/N полимеров это рабочая оценка O/F.
    return c + h / 4.0 - o / 2.0


def alpha_to_of(fuel: str, oxidizer: str, alpha: float, db: Optional[Mapping[str, Any]] = None) -> float:
    db = db or load_thermo_db()
    f = db["fuels"][fuel]
    ox = db["oxidizers"][oxidizer]
    fuel_mm = molar_mass_g_mol(f["formula"])
    ox_mm = float(ox.get("molar_mass_g_mol") or molar_mass_g_mol(ox["formula"]))
    o2_st = stoich_o2_moles_for_fuel(f["formula"])
    return float(alpha) * o2_st * ox_mm / fuel_mm


def of_to_alpha(fuel: str, oxidizer: str, of: float, db: Optional[Mapping[str, Any]] = None) -> float:
    db = db or load_thermo_db()
    return float(of) / alpha_to_of(fuel, oxidizer, 1.0, db)


def _read_tools_config() -> dict[str, Any]:
    if DEFAULT_TOOLS_CONFIG.exists():
        try:
            return json.loads(DEFAULT_TOOLS_CONFIG.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def _path_is_exe(p: Path) -> bool:
    return p.exists() and p.is_file() and os.access(p, os.X_OK)


def _find_executable(names: list[str], env_var: str, extra_dirs: list[Path]) -> Optional[Path]:
    env = os.environ.get(env_var)
    if env and _path_is_exe(Path(env)):
        return Path(env).resolve()
    cfg = _read_tools_config()
    key = env_var.lower().replace("_bin", "")
    for k in (env_var, key, key + "_bin"):
        v = cfg.get(k)
        if v and _path_is_exe(Path(v)):
            return Path(v).resolve()
    for name in names:
        found = shutil.which(name)
        if found:
            return Path(found).resolve()
    for d in extra_dirs:
        for name in names:
            p = d / name
            if _path_is_exe(p):
                return p.resolve()
    return None


# ── Табличный fallback ───────────────────────────────────────────────────────

class ReferenceTableProvider(BaseThermoProvider):
    name = "reference_table"

    def run(self, inp: ThermoInput) -> ThermoResult:
        of = inp.resolved_of(self.db)
        # Ищем точное совпадение в reference_points. Это аварийный fallback, а не расчетный код.
        best = None
        for item in self.db.get("reference_points", {}).values():
            if item.get("fuel") == inp.fuel and item.get("oxidizer") == inp.oxidizer:
                best = item
                if inp.alpha is not None and abs(float(item.get("alpha", -999)) - float(inp.alpha)) < 1e-9:
                    break
        if best is None:
            raise ThermoProviderError(f"Нет reference point для {inp.fuel}+{inp.oxidizer}")
        res = ThermoResult(
            provider=self.name,
            fuel=inp.fuel,
            oxidizer=inp.oxidizer,
            pc_pa=inp.pc_pa,
            pe_pa=inp.pe_pa,
            of=of,
            alpha=inp.alpha,
            T_c_K=best.get("T_c_K"),
            gamma=best.get("gamma"),
            molar_mass_kg_mol=best.get("molar_mass_kg_mol"),
            cstar_m_s=best.get("cstar_m_s"),
            Isp_s=best.get("Isp_s"),
            We_m_s=best.get("We_m_s"),
            eps=inp.eps,
            meta={"source": "data/thermo_components.yaml reference_points", "note": best.get("description")},
        )
        if res.molar_mass_kg_mol:
            res.R_specific_J_kgK = R_UNIVERSAL / res.molar_mass_kg_mol
        if res.Isp_s and res.We_m_s is None:
            res.We_m_s = res.Isp_s * G0
        res.validate_minimum()
        return res


# ── RocketCEA provider ───────────────────────────────────────────────────────

class RocketCEAProvider(BaseThermoProvider):
    name = "rocketcea"
    _registered = False

    def available(self) -> bool:
        try:
            import rocketcea  # noqa: F401
            return True
        except Exception:
            return False

    def _register_cards(self) -> None:
        if RocketCEAProvider._registered:
            return
        try:
            from rocketcea.cea_obj import add_new_fuel, add_new_oxidizer
        except Exception as exc:
            raise ThermoProviderError("rocketcea не установлен") from exc
        for ox_name, ox in self.db.get("oxidizers", {}).items():
            card = ox.get("cea_card")
            if card:
                add_new_oxidizer(ox_name, card)
        for fuel_name, fuel in self.db.get("fuels", {}).items():
            card = fuel.get("cea_card")
            if card:
                add_new_fuel(fuel_name, card)
        RocketCEAProvider._registered = True

    def run(self, inp: ThermoInput) -> ThermoResult:
        if not self.available():
            raise ThermoProviderError("rocketcea не установлен. Установи: pip install rocketcea")
        self._register_cards()
        from rocketcea.cea_obj_w_units import CEA_Obj

        of = inp.resolved_of(self.db)
        pc_bar = inp.pc_pa / 1.0e5
        pe_bar = inp.pe_pa / 1.0e5
        cea = CEA_Obj(
            oxName=inp.oxidizer,
            fuelName=inp.fuel,
            isp_units="sec",
            cstar_units="m/s",
            pressure_units="Bar",
            temperature_units="K",
        )
        eps = inp.eps
        if eps is None:
            eps = cea.get_eps_at_PcOvPe(Pc=pc_bar, MR=of, PcOvPe=pc_bar / pe_bar)
        T_c = cea.get_Tcomb(Pc=pc_bar, MR=of)
        cstar = cea.get_Cstar(Pc=pc_bar, MR=of)
        mol_wt_g_mol, gamma = cea.get_Throat_MolWt_gamma(Pc=pc_bar, MR=of, eps=eps)
        isp_vac = cea.get_Isp(Pc=pc_bar, MR=of, eps=eps)
        isp_sea = cea.estimate_Ambient_Isp(Pc=pc_bar, MR=of, eps=eps, Pamb=pe_bar)[0]
        M_kg_mol = mol_wt_g_mol / 1000.0
        res = ThermoResult(
            provider=self.name,
            fuel=inp.fuel,
            oxidizer=inp.oxidizer,
            pc_pa=inp.pc_pa,
            pe_pa=inp.pe_pa,
            of=of,
            alpha=inp.alpha,
            T_c_K=T_c,
            gamma=gamma,
            molar_mass_kg_mol=M_kg_mol,
            R_specific_J_kgK=R_UNIVERSAL / M_kg_mol,
            cstar_m_s=cstar,
            Isp_s=isp_sea,
            Isp_vac_s=isp_vac,
            We_m_s=isp_sea * G0,
            eps=eps,
            meta={"pc_bar": pc_bar, "pe_bar": pe_bar},
        )
        res.validate_minimum()
        return res


# ── pypropep provider ────────────────────────────────────────────────────────

class PyProPEPProvider(BaseThermoProvider):
    """Python wrapper for pypropep when it is available on the local system."""
    name = "pypropep"

    def available(self) -> bool:
        try:
            import pypropep  # noqa: F401
            return True
        except Exception:
            return False

    def run(self, inp: ThermoInput) -> ThermoResult:
        if not self.available():
            raise ThermoProviderError("pypropep не установлен или несовместим с текущим Python")
        import pypropep as ppp

        of = inp.resolved_of(self.db)
        ppp.init()
        fuel_alias = self.db["fuels"][inp.fuel].get("propep_name", inp.fuel)
        ox_alias = self.db["oxidizers"][inp.oxidizer].get("propep_name", inp.oxidizer)
        try:
            fuel = ppp.PROPELLANTS[fuel_alias]
            ox = ppp.PROPELLANTS[ox_alias]
        except KeyError as exc:
            raise ThermoProviderError(
                f"Компонент {exc.args[0]!r} не найден в базе pypropep. "
                f"Проверь propep_name в data/thermo_components.yaml"
            ) from exc
        sp = ppp.ShiftingPerformance()
        sp.add_propellants_by_mass([(fuel, 1.0), (ox, of)])
        sp.set_state(P=inp.pc_pa / 101325.0, Pe=inp.pe_pa / 101325.0)
        perf = sp.performance
        # Атрибуты pypropep различаются по сборкам; берем мягко.
        T_c = getattr(perf, "temperature", None) or getattr(perf, "T", None)
        cstar = getattr(perf, "cstar", None)
        isp = getattr(perf, "Isp", None) or getattr(perf, "isp", None)
        gamma = getattr(perf, "gamma", None)
        mol_wt = getattr(perf, "mol_weight", None) or getattr(perf, "molecular_weight", None)
        if mol_wt and mol_wt > 1.0:
            mol_wt = mol_wt / 1000.0
        res = ThermoResult(
            provider=self.name,
            fuel=inp.fuel,
            oxidizer=inp.oxidizer,
            pc_pa=inp.pc_pa,
            pe_pa=inp.pe_pa,
            of=of,
            alpha=inp.alpha,
            T_c_K=T_c,
            gamma=gamma,
            molar_mass_kg_mol=mol_wt,
            R_specific_J_kgK=(R_UNIVERSAL / mol_wt if mol_wt else None),
            cstar_m_s=cstar,
            Isp_s=isp,
            We_m_s=(isp * G0 if isp else None),
            eps=inp.eps,
        )
        res.validate_minimum()
        return res


# ── CPROPEP provider ─────────────────────────────────────────────────────────

class CProPEPProvider(BaseThermoProvider):
    """
    CLI provider for CPROPEP/ProPEP-like executables.

    CPROPEP historical command formats differ. Therefore the wrapper keeps input
    in a simple template and uses robust regex parsing. If your binary requires a
    different input syntax, edit examples/cpropep_case.tpl only; Python code can stay intact.
    """
    name = "cpropep"

    def __init__(self, db: Optional[Mapping[str, Any]] = None, bin_path: Optional[str | Path] = None,
                 template_path: Optional[str | Path] = None, timeout_s: int = 60):
        super().__init__(db)
        self.bin_path = Path(bin_path).resolve() if bin_path else self.find_binary()
        self.template_path = Path(template_path) if template_path else PROJECT_ROOT / "examples" / "cpropep_case.tpl"
        self.timeout_s = timeout_s

    @staticmethod
    def find_binary() -> Optional[Path]:
        return _find_executable(
            names=["cpropep", "cpropep.exe", "propep", "propep.exe", "pep", "pep.exe"],
            env_var="CPROPEP_BIN",
            extra_dirs=[
                PROJECT_ROOT,
                PROJECT_ROOT / "external" / "cpropep",
                PROJECT_ROOT / "external" / "cpropep" / "bin",
                PROJECT_ROOT / "external" / "propep",
                PROJECT_ROOT / "external" / "propep" / "bin",
            ],
        )

    def available(self) -> bool:
        return self.bin_path is not None and _path_is_exe(self.bin_path)

    def _render_template(self, inp: ThermoInput, of: float) -> str:
        fuel = self.db["fuels"][inp.fuel]
        ox = self.db["oxidizers"][inp.oxidizer]
        template = self.template_path.read_text(encoding="utf-8") if self.template_path.exists() else "{fuel_propep} 1\n{oxidizer_propep} {of}\n"
        return template.format(
            fuel=inp.fuel,
            oxidizer=inp.oxidizer,
            fuel_propep=fuel.get("propep_name", inp.fuel),
            oxidizer_propep=ox.get("propep_name", inp.oxidizer),
            of=of,
            alpha=inp.alpha if inp.alpha is not None else of_to_alpha(inp.fuel, inp.oxidizer, of, self.db),
            pc_atm=inp.pc_pa / 101325.0,
            pe_atm=inp.pe_pa / 101325.0,
            pc_bar=inp.pc_pa / 1e5,
            pe_bar=inp.pe_pa / 1e5,
            pc_pa=inp.pc_pa,
            pe_pa=inp.pe_pa,
            eps=inp.eps if inp.eps is not None else "AUTO",
        )

    @staticmethod
    def _parse_output(text: str) -> dict[str, Optional[float]]:
        def grab(patterns: list[str]) -> Optional[float]:
            for pat in patterns:
                m = re.search(pat, text, flags=re.IGNORECASE | re.MULTILINE)
                if m:
                    try:
                        return float(m.group(1).replace(",", "."))
                    except Exception:
                        pass
            return None
        return {
            "T_c_K": grab([r"(?:combustion\s+temperature|chamber\s+temperature|t\s*comb|tc)[^0-9+\-.]{0,40}([0-9]+(?:[\.,][0-9]+)?)"]),
            "gamma": grab([r"(?:gamma|kappa|specific\s+heat\s+ratio)[^0-9+\-.]{0,40}([0-9]+(?:[\.,][0-9]+)?)"]),
            "molar_mass": grab([r"(?:molecular\s+weight|mol\.?\s*wt|molar\s+mass)[^0-9+\-.]{0,40}([0-9]+(?:[\.,][0-9]+)?)"]),
            "cstar_m_s": grab([r"(?:c\*|cstar|characteristic\s+velocity)[^0-9+\-.]{0,40}([0-9]+(?:[\.,][0-9]+)?)"]),
            "Isp_s": grab([r"(?:specific\s+impulse|isp|i\s*sp)[^0-9+\-.]{0,40}([0-9]+(?:[\.,][0-9]+)?)"]),
            "We_m_s": grab([r"(?:exhaust\s+velocity|effective\s+exhaust|we)[^0-9+\-.]{0,40}([0-9]+(?:[\.,][0-9]+)?)"]),
        }

    def run(self, inp: ThermoInput) -> ThermoResult:
        if not self.available():
            raise ThermoProviderError("CPROPEP/ProPEP binary not found. Run: python tools/install_propep.py --yes")
        assert self.bin_path is not None
        of = inp.resolved_of(self.db)
        with tempfile.TemporaryDirectory(prefix="cpropep_run_") as td:
            run_dir = Path(td)
            case_file = run_dir / "case.inp"
            case_file.write_text(self._render_template(inp, of), encoding="utf-8")
            attempts = [
                [str(self.bin_path), str(case_file)],
                [str(self.bin_path)],
            ]
            last = None
            for i, cmd in enumerate(attempts):
                try:
                    if i == 0:
                        proc = subprocess.run(cmd, cwd=run_dir, text=True, capture_output=True, timeout=self.timeout_s)
                    else:
                        proc = subprocess.run(cmd, cwd=run_dir, input=case_file.read_text(encoding="utf-8"), text=True,
                                              capture_output=True, timeout=self.timeout_s)
                    text = proc.stdout + "\n" + proc.stderr
                    # Подмешиваем созданные output-файлы, если CLI пишет результат в файл.
                    for f in run_dir.iterdir():
                        if f.is_file() and f.suffix.lower() in {".out", ".txt", ".lis", ".lst"}:
                            try:
                                text += "\n" + f.read_text(encoding="utf-8", errors="ignore")
                            except Exception:
                                pass
                    if proc.returncode == 0 and len(text.strip()) > 0:
                        parsed = self._parse_output(text)
                        break
                    last = text
                except Exception as exc:
                    last = repr(exc)
            else:
                raise ThermoProviderError(f"CPROPEP failed. Last output:\n{last}")
        M = parsed.get("molar_mass")
        # CPROPEP usually prints g/mol. Convert to kg/mol if needed.
        M_kg_mol = None if M is None else (M / 1000.0 if M > 1.0 else M)
        isp = parsed.get("Isp_s")
        we = parsed.get("We_m_s") or (isp * G0 if isp else None)
        res = ThermoResult(
            provider=self.name,
            fuel=inp.fuel,
            oxidizer=inp.oxidizer,
            pc_pa=inp.pc_pa,
            pe_pa=inp.pe_pa,
            of=of,
            alpha=inp.alpha,
            T_c_K=parsed.get("T_c_K"),
            gamma=parsed.get("gamma"),
            molar_mass_kg_mol=M_kg_mol,
            R_specific_J_kgK=(R_UNIVERSAL / M_kg_mol if M_kg_mol else None),
            cstar_m_s=parsed.get("cstar_m_s"),
            Isp_s=isp,
            We_m_s=we,
            eps=inp.eps,
            raw_text=text,
            meta={"binary": str(self.bin_path), "template": str(self.template_path)},
        )
        # Не требуем все поля: старые ProPEP-сборки могут печатать не всё.
        res.validate_minimum()
        return res


# ── TermoRAS provider ───────────────────────────────────────────────────────

class TermorasProvider(BaseThermoProvider):
    """Wrapper for a local TermoRAS executable placed near the notebook/project."""
    name = "termoras"

    def __init__(self, db: Optional[Mapping[str, Any]] = None, bin_path: Optional[str | Path] = None,
                 template_path: Optional[str | Path] = None, timeout_s: int = 60):
        super().__init__(db)
        self.bin_path = Path(bin_path).resolve() if bin_path else self.find_binary()
        self.template_path = Path(template_path) if template_path else PROJECT_ROOT / "examples" / "termoras_case.tpl"
        self.timeout_s = timeout_s

    @staticmethod
    def find_binary() -> Optional[Path]:
        cwd = Path.cwd()
        return _find_executable(
            names=["termoras", "TermoRAS", "Termoras", "TERMORAS", "termoras.exe", "TermoRAS.exe"],
            env_var="TERMORAS_BIN",
            extra_dirs=[cwd, PROJECT_ROOT, PROJECT_ROOT / "external" / "termoras", PROJECT_ROOT / "notebooks"],
        )

    def available(self) -> bool:
        return self.bin_path is not None and _path_is_exe(self.bin_path)

    def _render_template(self, inp: ThermoInput, of: float) -> str:
        fuel = self.db["fuels"][inp.fuel]
        ox = self.db["oxidizers"][inp.oxidizer]
        template = self.template_path.read_text(encoding="utf-8") if self.template_path.exists() else ""
        return template.format(
            fuel=inp.fuel,
            oxidizer=inp.oxidizer,
            fuel_termoras=fuel.get("termoras_name", inp.fuel),
            oxidizer_termoras=ox.get("termoras_name", inp.oxidizer),
            of=of,
            alpha=inp.alpha if inp.alpha is not None else of_to_alpha(inp.fuel, inp.oxidizer, of, self.db),
            pc_atm=inp.pc_pa / 101325.0,
            pe_atm=inp.pe_pa / 101325.0,
            pc_bar=inp.pc_pa / 1e5,
            pe_bar=inp.pe_pa / 1e5,
            pc_pa=inp.pc_pa,
            pe_pa=inp.pe_pa,
            eps=inp.eps if inp.eps is not None else "AUTO",
        )

    @staticmethod
    def _parse_output(text: str) -> dict[str, Optional[float]]:
        def grab(patterns: list[str]) -> Optional[float]:
            for pat in patterns:
                m = re.search(pat, text, flags=re.IGNORECASE | re.MULTILINE)
                if m:
                    try:
                        return float(m.group(1).replace(",", "."))
                    except Exception:
                        pass
            return None
        return {
            "T_c_K": grab([
                r"(?:T\s*[cс]|Tc|Температура\s+(?:в\s+)?(?:камере|КС)|температура\s+горения)[^0-9+\-.]{0,50}([0-9]+(?:[\.,][0-9]+)?)",
            ]),
            "gamma": grab([
                r"(?:gamma|kappa|показатель\s+адиабаты|адиабат[аы])[^0-9+\-.]{0,50}([0-9]+(?:[\.,][0-9]+)?)",
            ]),
            "molar_mass": grab([
                r"(?:mu|мю|молярная\s+масса|molecular\s+weight)[^0-9+\-.]{0,50}([0-9]+(?:[\.,][0-9]+)?)",
            ]),
            "cstar_m_s": grab([
                r"(?:c\*|cstar|характеристическая\s+скорость)[^0-9+\-.]{0,50}([0-9]+(?:[\.,][0-9]+)?)",
            ]),
            "Isp_s": grab([
                r"(?:I\s*уд|Isp|удельный\s+импульс)[^0-9+\-.]{0,50}([0-9]+(?:[\.,][0-9]+)?)",
            ]),
            "We_m_s": grab([
                r"(?:W\s*e|We|скорость\s+истечения|эффективная\s+скорость)[^0-9+\-.]{0,50}([0-9]+(?:[\.,][0-9]+)?)",
            ]),
        }

    def run(self, inp: ThermoInput) -> ThermoResult:
        if not self.available():
            raise ThermoProviderError(
                "TermoRAS executable not found. Put it next to the notebook/project or set TERMORAS_BIN=/path/to/termoras"
            )
        assert self.bin_path is not None
        of = inp.resolved_of(self.db)
        with tempfile.TemporaryDirectory(prefix="termoras_run_") as td:
            run_dir = Path(td)
            case_file = run_dir / "case.trs"
            case_file.write_text(self._render_template(inp, of), encoding="utf-8")
            proc = subprocess.run([str(self.bin_path), str(case_file)], cwd=run_dir, text=True,
                                  capture_output=True, timeout=self.timeout_s)
            text = proc.stdout + "\n" + proc.stderr
            for f in run_dir.iterdir():
                if f.is_file() and f.suffix.lower() in {".out", ".txt", ".res", ".lst", ".lis"}:
                    text += "\n" + f.read_text(encoding="utf-8", errors="ignore")
            if proc.returncode != 0 and not text.strip():
                raise ThermoProviderError(f"TermoRAS failed with code {proc.returncode}")
        parsed = self._parse_output(text)
        M = parsed.get("molar_mass")
        M_kg_mol = None if M is None else (M / 1000.0 if M > 1.0 else M)
        isp = parsed.get("Isp_s")
        we = parsed.get("We_m_s") or (isp * G0 if isp else None)
        res = ThermoResult(
            provider=self.name,
            fuel=inp.fuel,
            oxidizer=inp.oxidizer,
            pc_pa=inp.pc_pa,
            pe_pa=inp.pe_pa,
            of=of,
            alpha=inp.alpha,
            T_c_K=parsed.get("T_c_K"),
            gamma=parsed.get("gamma"),
            molar_mass_kg_mol=M_kg_mol,
            R_specific_J_kgK=(R_UNIVERSAL / M_kg_mol if M_kg_mol else None),
            cstar_m_s=parsed.get("cstar_m_s"),
            Isp_s=isp,
            We_m_s=we,
            eps=inp.eps,
            raw_text=text,
            meta={"binary": str(self.bin_path), "template": str(self.template_path)},
        )
        res.validate_minimum()
        return res


# ── Auto provider ────────────────────────────────────────────────────────────

class AutoThermoProvider(BaseThermoProvider):
    name = "auto"

    def __init__(self, db: Optional[Mapping[str, Any]] = None,
                 order: tuple[type[BaseThermoProvider], ...] = (TermorasProvider, CProPEPProvider, PyProPEPProvider, RocketCEAProvider, ReferenceTableProvider)):
        super().__init__(db)
        self.order = order

    def run(self, inp: ThermoInput) -> ThermoResult:
        errors = []
        for cls in self.order:
            provider = cls(self.db)
            try:
                if not provider.available():
                    errors.append(f"{provider.name}: unavailable")
                    continue
                return provider.run(inp)
            except Exception as exc:
                errors.append(f"{provider.name}: {exc}")
        raise ThermoProviderError("No ThermoProvider succeeded:\n" + "\n".join(errors))


def make_available_providers(db: Optional[Mapping[str, Any]] = None) -> list[BaseThermoProvider]:
    db = db or load_thermo_db()
    providers: list[BaseThermoProvider] = []
    for cls in (TermorasProvider, CProPEPProvider, PyProPEPProvider, RocketCEAProvider, ReferenceTableProvider):
        p = cls(db)
        if p.available():
            providers.append(p)
    return providers
