"""Check fictional configuration proposals without deploying them."""

import argparse
import json
from pathlib import Path

from . import catalog, proposals


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('catalog', type=Path)
    sub = parser.add_subparsers(dest='action', required=True)
    inspect = sub.add_parser('show')
    inspect.add_argument('stage')
    preview = sub.add_parser('preview')
    preview.add_argument('proposal', type=Path)
    options = parser.parse_args()
    try:
        inventory = catalog.load(options.catalog)
        if options.action == 'show':
            result = catalog.current(inventory, options.stage)
        else:
            result = proposals.preview(inventory, proposals.load(options.proposal))
    except (OSError, KeyError, TypeError, ValueError) as error:
        parser.exit(2, f'{error}\n')
    print(json.dumps({'revision': inventory.revision, 'result': result}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
