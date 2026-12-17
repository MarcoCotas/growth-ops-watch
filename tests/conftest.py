import importlib.util
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _load_generator():
    spec = importlib.util.spec_from_file_location("generate_data", ROOT / "scripts" / "generate_data.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


gen = _load_generator()


@pytest.fixture
def generator():
    return gen


@pytest.fixture
def planted_dir(tmp_path):
    folder = tmp_path / "planted"
    gen.write_day(folder, gen.build_day(gen.PLANTED_DAY, planted=True))
    return folder


@pytest.fixture
def clean_dir(tmp_path):
    folder = tmp_path / "clean"
    gen.write_day(folder, gen.build_day(gen.CLEAN_DAY, planted=False))
    return folder


@pytest.fixture
def config_path(tmp_path):
    target = tmp_path / "config.toml"
    shutil.copy(ROOT / "config.toml", target)
    return target
