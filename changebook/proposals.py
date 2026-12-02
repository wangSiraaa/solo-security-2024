"""Compare a proposal against a read-only configuration baseline."""

from pathlib import Path
import json

from .catalog import Catalog, current


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding='utf-8'))


def preview(catalog: Catalog, proposal: dict) -> list[dict]:
    stage = proposal['stage']
    current_values = current(catalog, stage)
    result = []
    for name, value in sorted(proposal['changes'].items()):
        setting = catalog.settings[name]
        checked = setting.check(value)
        result.append({
            'setting': name,
            'owner': setting.owner,
            'before': current_values[name],
            'after': checked,
            'changed': current_values[name] != checked,
        })
    return result
