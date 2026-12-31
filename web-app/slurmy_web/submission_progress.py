"""What a preparation or submission is doing now, from the lines that it prints."""
import re
import time

_COUNT = re.compile(r'(\d+)/(\d+)')


def current(log):
    """The latest visible step: its name, details, and the percentage done, or None if that cannot be known."""
    step = dict(name='Preparing submission files…', detail='', percent=None)
    for line in log.splitlines():
        kind, _, rest = line.partition(': ')
        rest = rest.strip()
        if kind == 'Preparation progress':
            step = _counted('Preparing', *_label_and_count(rest))
        elif kind == 'Build progress':
            # The resource that is being built; how long that takes is unknown.
            step = dict(name='Building', detail=rest, percent=None)
        elif kind == 'Packaging progress':
            step = dict(name='Packaging', detail=rest.partition(': ')[2], percent=None)
        elif kind == 'Upload progress':
            percent = re.search(r'\((\d+)%\)', rest)
            step = dict(name='Uploading', detail=rest, percent=int(percent[1]) if percent else None)
            if rest.startswith('complete'):
                step = dict(name='Unpacking on the cluster', detail='', percent=None)
        elif kind == 'Submission phase':
            step = dict(name=rest, detail='', percent=None)
        elif kind in ('Submission waiting', 'Submission waiting locally'):
            step = dict(name='Waiting', detail=rest, percent=None)
        elif kind in ('Submission progress', 'Submission complete') or re.fullmatch(r'Batch \d+', kind) and rest.endswith(' accepted)'):
            step = _counted('Submitting batches', '', _COUNT.search(rest), ' accepted')
    return step


def _label_and_count(text):
    label, _, count = text.rpartition(': ')
    found = _COUNT.fullmatch(count)
    return (label, found) if found else (text, None)


def _counted(name, label, count, ending=''):
    if not count:
        return dict(name=name, detail=label, percent=None)
    done, total = int(count[1]), int(count[2])
    return dict(name=name, detail=(label + ': ' if label else '') + f'{done:,} of {total:,}' + ending, percent=100 * done // total if total else None)


def text(step):
    return step['name'] + (' · ' + step['detail'] if step['detail'] else '')


def follow(operation, step):
    """STEP with the seconds since this OPERATION was first seen doing it."""
    if operation.get('step') != step['name']:
        operation.update(step=step['name'], step_started=time.time())
    return {**step, 'seconds': round(time.time() - operation['step_started'])}


def shorter(log):
    """LOG with only the latest of consecutive reports about the upload."""
    lines = log.split('\n')
    return '\n'.join(line for line, following in zip(lines, lines[1:] + ['']) if not (line.startswith('Upload progress: ') and following.startswith('Upload progress: ')))
