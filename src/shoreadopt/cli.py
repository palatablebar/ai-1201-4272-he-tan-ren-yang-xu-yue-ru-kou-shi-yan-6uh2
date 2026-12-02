import argparse
import json
import os
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory

from .desk import IntakeDesk
from .gateway import serve
from .schema import ContractError


ROOT = Path(__file__).resolve().parents[2]
SAMPLES = ROOT / 'sample_data' / 'riparian_intake_channels.json'
LOOKUP = 'route-renewal'
EXPERIMENT = True


def read_input(path):
    if path == '-':
        return json.load(sys.stdin)
    return json.loads(Path(path).read_text(encoding='utf-8'))


def deliver(value):
    print(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False))


def trace_case(desk, sample):
    first = desk.publish(sample['seed'])
    normal = desk.lookup(sample['demand'])
    damaged = desk.publish(sample['change'])
    degraded = desk.lookup(sample['degraded'])
    if EXPERIMENT:
        observation = sample['feedback'] | {'exposure': degraded['request']}
        outcome = desk.feedback(observation)
    else:
        outcome = None
    receipt = desk.publish(sample['restore'])
    restored = desk.lookup(sample['recheck'])
    return {'installation': first, 'normal': normal, 'change': damaged, 'degraded': degraded,
            'feedback': outcome, 'restore': receipt, 'recheck': restored, 'journal': desk.status()}


def stage(args):
    return IntakeDesk(args.db).publish(read_input(args.input))


def query(args):
    return IntakeDesk(args.db).lookup(read_input(args.input))


def install(args):
    source = read_input(args.sample)
    return IntakeDesk(args.db).publish(source['seed'])


def report(args):
    return IntakeDesk(args.db).status()


def listen(args):
    return serve(args.host, args.port, args.db, args.gateway)


def walkthrough(args):
    with TemporaryDirectory(prefix='shoreadopt-run-') as directory:
        return trace_case(IntakeDesk(Path(directory)/'walk.db'), read_input(args.sample))


def receive(args):
    return IntakeDesk(args.db).feedback(read_input(args.input))


def parser():
    base = argparse.ArgumentParser(prog='shoreadopt', description='河滩认养续约入口实验')
    base.add_argument('--db', type=Path, default=os.environ.get('DESK_DATABASE', 'state/shoreadopt.sqlite3'))
    verbs = base.add_subparsers(required=True, title='本机操作')
    plans = [('publish',stage,'input'),(LOOKUP,query,'input'),('seed',install,'--sample'),
             ('demo',walkthrough,'--sample'),('status',report,None),('serve',listen,None)]
    if EXPERIMENT:
        plans.append(('feedback',receive,'input'))
    for command, function, argument in plans:
        entry = verbs.add_parser(command)
        entry.set_defaults(run=function)
        if argument == '--sample':
            entry.add_argument(argument, type=Path, default=SAMPLES)
        elif argument:
            entry.add_argument(argument)
        if function is listen:
            entry.add_argument('--host', default='127.0.0.1')
            entry.add_argument('--port', type=int, default=8000)
            entry.add_argument('--gateway', type=Path, default=ROOT/'configs'/'demo-access.json')
    return base


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        answer = args.run(args)
        if answer is not None:
            deliver(answer)
    except (ValueError, OSError, sqlite3.Error, KeyError) as issue:
        code = issue.code if isinstance(issue, ContractError) else 'input_or_storage'
        error = {'detail':str(issue),'code':code}
        sys.stderr.write(json.dumps({'error':error},ensure_ascii=False) + '\n')
        return 2
    return 0
