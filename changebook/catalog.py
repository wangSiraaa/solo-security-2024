"""Load configuration definitions and current values for a preview."""

from dataclasses import dataclass
from pathlib import Path
import json


KINDS = {'integer': int, 'boolean': bool, 'text': str}


@dataclass(frozen=True)
class Setting:
    owner: str
    kind: str
    default: object

    def check(self, value: object) -> object:
        if type(value) is not KINDS[self.kind]:
            raise ValueError(f'expected {self.kind}')
        return value


@dataclass(frozen=True)
class Catalog:
    revision: str
    settings: dict[str, Setting]
    stages: dict[str, dict[str, object]]


def load(path: Path) -> Catalog:
    data = json.loads(path.read_text(encoding='utf-8'))
    settings = {}
    for name, record in data['settings'].items():
        setting = Setting(record['owner'], record['kind'], record['default'])
        setting.check(setting.default)
        settings[name] = setting
    stages = {}
    for name, values in data['stages'].items():
        stages[name] = {
            setting: settings[setting].check(value) for setting, value in values.items()
        }
    return Catalog(data['revision'], settings, stages)


def current(catalog: Catalog, stage: str) -> dict[str, object]:
    values = {name: setting.default for name, setting in catalog.settings.items()}
    return values | catalog.stages[stage]
