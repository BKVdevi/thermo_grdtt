# ThermoProvider: TermoRAS + ProPEP/CPROPEP для Linux/Jupyter

Пакет добавляет единый Python-интерфейс для термодинамики ракетного расчета:

- `TermorasProvider` — запускает локальный исполняемый файл TermoRAS;
- `CProPEPProvider` — запускает CPROPEP/ProPEP-like CLI;
- `PyProPEPProvider` — пробует старый Python-интерфейс `pypropep`, если он установлен;
- `RocketCEAProvider` — опциональная сверка через RocketCEA/NASA CEA;
- `ReferenceTableProvider` — аварийная контрольная база для точки GOX + HDPE, α=0.55;
- `AutoThermoProvider` — выбирает первый доступный провайдер в порядке TermoRAS → CPROPEP → pypropep → RocketCEA → reference.

## Быстрый старт Linux

```bash
cd thermo_provider_pack
chmod +x start.sh
./start.sh setup
./start.sh install-pep     # автоматически скачать/собрать CPROPEP, если возможно
./start.sh                 # запустить Jupyter
```

Открыть ноутбук:

```text
notebooks/01_thermo_provider_propep_termoras.ipynb
```

## TermoRAS

Положи исполняемый файл TermoRAS рядом с проектом или рядом с ноутбуком:

```text
thermo_provider_pack/termoras
```

или укажи явно:

```bash
export TERMORAS_BIN=/absolute/path/to/termoras
./start.sh
```

Шаблон ввода находится в:

```text
examples/termoras_case.tpl
```

Поскольку у разных сборок TermoRAS формат CLI может отличаться, шаблон нужно один раз подстроить под твой исполняемый файл. Парсер результата уже ищет типовые русские и английские поля: `Tc`, `Температура в КС`, `gamma`, `показатель адиабаты`, `mu`, `молярная масса`, `Isp`, `Iуд`, `We`.

## ProPEP / CPROPEP

На Linux вместо старого Windows/DOS ProPEP используется CPROPEP. Автоустановка:

```bash
./start.sh install-pep
```

Если сборка требует системных пакетов:

```bash
sudo apt update
sudo apt install git cmake build-essential
./start.sh install-pep
```

Результат установки записывается в `.thermo_tools.json`. Можно также указать свой бинарник:

```bash
export CPROPEP_BIN=/absolute/path/to/cpropep
```

Шаблон ввода:

```text
examples/cpropep_case.tpl
```

## Пример API

```python
from src.thermo_provider import ThermoInput, AutoThermoProvider, load_thermo_db

DB = load_thermo_db()
thermo = AutoThermoProvider(DB)
res = thermo.run(ThermoInput(fuel="HDPE", oxidizer="GOX", alpha=0.55, pc_pa=3e6, pe_pa=101330.0))
print(res.to_dict())
```

## Контрольная точка

В `data/thermo_components.yaml` внесена контрольная точка проекта:

- топливо: `HDPE` / ПНД;
- окислитель: `GOX`;
- `alpha = 0.55`;
- `Pc = 3.0 МПа`;
- `T_c = 3530 K`;
- `gamma = 1.215`;
- `M = 0.0202 кг/моль`;
- `Isp = 267.9 с`;
- `We = 2628 м/с`.

Это не замена внешнему термохимическому расчетчику, а fallback, чтобы остальной расчетный пайплайн работал до подключения TermoRAS/CPROPEP.
