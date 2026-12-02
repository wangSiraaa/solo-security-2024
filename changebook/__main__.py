"""Command line for configuration previews and the sample-room custody register."""

import argparse
import json
import sys
from pathlib import Path

from . import catalog, custody, proposals, room as room_mod
from .ledger import FileJournal, Journal, TamperError


def _load_json(path: Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _engine(options) -> custody.CustodyEngine:
    config = room_mod.load(options.room)
    if options.journal:
        ledger = FileJournal(Path(options.journal))
    else:
        ledger = Journal()
    return custody.CustodyEngine(config, ledger)


def _print(result) -> None:
    print(json.dumps(result, ensure_ascii=False, indent=2))


SUBCOMMANDS = {'show', 'preview', 'room', 'register', 'refuse', 'plan-preview', 'commit',
               'grant', 'hold', 'release-hold', 'open-carton', 'open-box', 'reseal',
               'handover', 'deliver-unopened', 'close', 'trace', 'report',
               'release-check', 'verify'}


def _reorder_legacy_argv(argv: list[str]) -> list[str]:
    """Accept the legacy ``... catalog.json show practice`` positional style.

    Only the prefix before the subcommand is reordered; everything from the
    subcommand on (including its own options) is left untouched.
    """
    for index, token in enumerate(argv):
        if token in SUBCOMMANDS:
            prefix, suffix = argv[:index], argv[index:]
            break
    else:
        prefix, suffix = argv, []
    if prefix and prefix[0] not in SUBCOMMANDS and any(
            token in SUBCOMMANDS for token in suffix):
        head = [token for token in prefix if not token.startswith('-')]
        flags = [token for token in prefix if token.startswith('-')]
        sub, sub_args = suffix[0], suffix[1:]
        return flags + [sub] + head + sub_args
    return prefix + suffix


def _extract_globals(argv: list[str]) -> tuple[dict, list[str]]:
    """Pull --room/--journal out of argv wherever they appear.

    Other options (e.g. a subparser's --to-party) and all positionals stay.
    """
    globals_ns = {'room': None, 'journal': None}
    rest: list[str] = []
    i = 0
    while i < len(argv):
        token = argv[i]
        if token in {'--room', '--journal'}:
            key = token.lstrip('-')
            globals_ns[key] = Path(argv[i + 1])
            i += 2
        elif any(token.startswith(flag + '=') for flag in ('--room', '--journal')):
            key, value = token.lstrip('-').split('=', 1)
            globals_ns[key] = Path(value)
            i += 1
        else:
            rest.append(token)
            i += 1
    return globals_ns, rest


def _plan_payload(data: dict) -> dict:
    """Accept either a bare plan or a commission file carrying a 'plan' key."""
    return data['plan'] if 'plan' in data and 'sealings' not in data else data


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--room', type=Path, help='sample room configuration JSON')
    parser.add_argument('--journal', type=Path, help='append-only custody journal file')
    sub = parser.add_subparsers(dest='action', required=True)

    inspect = sub.add_parser('show', help='show effective configuration for a stage')
    inspect.add_argument('catalog', type=Path)
    inspect.add_argument('stage')
    preview = sub.add_parser('preview', help='preview a configuration proposal')
    preview.add_argument('catalog', type=Path)
    preview.add_argument('proposal', type=Path)

    sub.add_parser('room', help='show room, pieces, containers and seal budget')

    register = sub.add_parser('register', help='register an unsettled original-seal commission')
    register.add_argument('commission', type=Path)

    refuse = sub.add_parser('refuse', help='record a commission the shift cannot take')
    refuse.add_argument('case_id')
    refuse.add_argument('reason')

    plan_preview = sub.add_parser('plan-preview', help='read-only check of a sealing plan')
    plan_preview.add_argument('plan', type=Path)

    commit = sub.add_parser('commit', help='spend seals and record the packing tree')
    commit.add_argument('plan', type=Path)

    grant = sub.add_parser('grant', help='record an owner-present opening authorization')
    grant.add_argument('auth_id')
    grant.add_argument('case_id')
    grant.add_argument('target')
    grant.add_argument('mode', choices=['open', 'unopened'])
    grant.add_argument('--to-party', dest='to_party')

    hold = sub.add_parser('hold', help='place a do-not-touch custody instruction')
    hold.add_argument('hold_id')
    hold.add_argument('case_id')
    hold.add_argument('instruction')

    release = sub.add_parser('release-hold', help='resolve a custody instruction')
    release.add_argument('hold_id')

    open_carton = sub.add_parser('open-carton', help='break a carton witness seal')
    open_carton.add_argument('carton')
    open_carton.add_argument('case_id')
    open_carton.add_argument('actor')
    open_carton.add_argument('auth_id')

    open_box = sub.add_parser('open-box', help='break an inner-box witness seal')
    open_box.add_argument('box')
    open_box.add_argument('case_id')
    open_box.add_argument('actor')
    open_box.add_argument('auth_id')

    reseal = sub.add_parser('reseal', help='apply a brand-new seal to an opened container')
    reseal.add_argument('container')
    reseal.add_argument('new_seal')
    reseal.add_argument('case_id')
    reseal.add_argument('actor')

    handover = sub.add_parser('handover', help='hand over a physically reachable piece')
    handover.add_argument('piece')
    handover.add_argument('case_id')
    handover.add_argument('actor')
    handover.add_argument('auth_id')
    handover.add_argument('--to-party', dest='to_party')

    unopened = sub.add_parser('deliver-unopened', help='deliver for authentication without opening')
    unopened.add_argument('case_id')
    unopened.add_argument('piece')
    unopened.add_argument('actor')
    unopened.add_argument('auth_id')
    unopened.add_argument('--to-party', dest='to_party')

    close = sub.add_parser('close', help='close a completed case')
    close.add_argument('case_id')

    trace = sub.add_parser('trace', help='continuous custody segments for one piece')
    trace.add_argument('piece')

    report = sub.add_parser('report', help='full case report; callable from any other counter')
    report.add_argument('case_id')

    check = sub.add_parser('release-check', help='which facts can still attest a piece')
    check.add_argument('case_id')
    check.add_argument('piece')

    sub.add_parser('verify', help='verify the journal hash chain')

    globals_ns, rest = _extract_globals(sys.argv[1:])
    # Global flags may also trail the subcommand; absorb them there as well.
    trailing, kept = _extract_globals(rest)
    if globals_ns['room'] is None:
        globals_ns['room'] = trailing['room']
    if globals_ns['journal'] is None:
        globals_ns['journal'] = trailing['journal']
    options = parser.parse_args(_reorder_legacy_argv(kept))
    if options.room is None:
        options.room = globals_ns['room']
    if options.journal is None:
        options.journal = globals_ns['journal']
    try:
        if options.action in {'show', 'preview'}:
            inventory = catalog.load(options.catalog)
            if options.action == 'show':
                result = catalog.current(inventory, options.stage)
            else:
                result = proposals.preview(
                    inventory, proposals.load(options.proposal))
            _print({'revision': inventory.revision, 'result': result})
            return

        if options.action == 'room':
            config = room_mod.load(options.room)
            _print({
                'room_id': config.room_id,
                'seal_budget': config.seal_budget,
                'available_seals': sorted(config.available_seals),
                'pieces': [vars(piece) for piece in config.pieces.values()],
                'containers': config.containers,
            })
            return

        engine = _engine(options)
        result = _dispatch(engine, options)
        _print(result)
    except (OSError, KeyError, TypeError, ValueError, TamperError) as error:
        parser.exit(2, f'{error}\n')


def _dispatch(engine: custody.CustodyEngine, options) -> object:
    action = options.action
    if action == 'register':
        data = _load_json(options.commission)
        stored = engine.register_commission(
            data['case_id'], data['owner'], data['service'],
            data['pieces'], data.get('note', ''))
        return {'stored_seq': stored.seq, 'case_id': data['case_id'],
                'status': 'commission_registered'}
    if action == 'refuse':
        stored = engine.refuse_commission(options.case_id, options.reason)
        return {'stored_seq': stored.seq, 'case_id': options.case_id,
                'status': 'refused', 'reason': options.reason}
    if action == 'plan-preview':
        return engine.preview_plan(_plan_payload(_load_json(options.plan)))
    if action == 'commit':
        plan = _plan_payload(_load_json(options.plan))
        events = engine.commit_plan(plan)
        return {'stored_seqs': [event.seq for event in events],
                'case_id': events[-1].payload['case_id'],
                'status': 'plan_committed',
                'journal_head': engine.journal.head()}
    if action == 'grant':
        stored = engine.grant_authorization(
            options.auth_id, options.case_id, options.target,
            options.mode, options.to_party)
        return {'stored_seq': stored.seq, 'auth_id': options.auth_id}
    if action == 'hold':
        stored = engine.place_hold(options.hold_id, options.case_id, options.instruction)
        return {'stored_seq': stored.seq, 'hold_id': options.hold_id, 'active': True}
    if action == 'release-hold':
        stored = engine.release_hold(options.hold_id)
        return {'stored_seq': stored.seq, 'hold_id': options.hold_id, 'active': False}
    if action == 'open-carton':
        stored = engine.open_carton(options.carton, options.case_id, options.actor, options.auth_id)
        return {'stored_seq': stored.seq, 'event': stored.payload}
    if action == 'open-box':
        stored = engine.open_box(options.box, options.case_id, options.actor, options.auth_id)
        return {'stored_seq': stored.seq, 'event': stored.payload}
    if action == 'reseal':
        stored = engine.reseal(options.container, options.new_seal, options.case_id, options.actor)
        return {'stored_seq': stored.seq, 'event': stored.payload}
    if action == 'handover':
        stored = engine.handover(options.piece, options.case_id, options.actor,
                                 options.auth_id, options.to_party)
        return {'stored_seq': stored.seq, 'event': stored.payload}
    if action == 'deliver-unopened':
        events = engine.deliver_unopened(options.case_id, options.piece, options.actor,
                                         options.auth_id, options.to_party)
        return {'stored_seqs': [event.seq for event in events]}
    if action == 'close':
        stored = engine.close_case(options.case_id)
        return {'stored_seq': stored.seq, 'case_id': options.case_id, 'status': 'closed'}
    if action == 'trace':
        return engine.trace_piece(options.piece)
    if action == 'report':
        return engine.case_report(options.case_id)
    if action == 'release-check':
        return engine.original_release_check(options.case_id, options.piece)
    if action == 'verify':
        engine.journal.verify()
        return {'ok': True, 'events': len(engine.journal.events),
                'head': engine.journal.head()}
    raise ValueError(f'unknown action {action}')


if __name__ == '__main__':
    main()
