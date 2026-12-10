"""Run source-level mutations in throwaway checkouts, never in the working service."""

import re
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

BASE = Path(__file__).resolve().parents[1]
MUTATIONS = (
    ('strict-gte', 'rules.py', "'gte': operator.ge", "'gte': operator.gt", 'numeric_predicate_truth_table'),
    ('exclusive-window', 'facts.py', 'event.ts - past.ts > window', 'event.ts - past.ts >= window', 'window_includes_exact_boundary'),
    ('no-expired-start-guard', 'session.py',
     'if asyncio.get_running_loop().time() >= received + COMMIT_BUDGET:', 'if False:', 'expired_start_cannot_create'),
)


def run():
    passed = 0
    for label, module, old, new, pattern in MUTATIONS:
        with TemporaryDirectory(prefix='.qa-mutation-', dir=BASE) as folder:
            local = Path(folder).resolve()
            assert BASE in local.parents
            shutil.copy2(BASE / 'main.py', local / 'main.py')
            shutil.copytree(BASE / 'nightbank', local / 'nightbank', ignore=shutil.ignore_patterns('__pycache__'))
            (local / 'tests').mkdir()
            for name in ('test_adversarial_qa.py', 'night_fixture.py'):
                shutil.copy2(BASE / 'tests' / name, local / 'tests' / name)
            source = local / 'nightbank' / module
            text = source.read_text(encoding='utf-8')
            assert text.count(old) == 1, label
            source.write_text(text.replace(old, new), encoding='utf-8')
            run = subprocess.run([sys.executable, '-B', '-m', 'pytest', '-q', '--tb=short',
                                  'tests/test_adversarial_qa.py', '-k', pattern], cwd=local,
                                 capture_output=True, text=True, timeout=25, check=False)
            # Pytest's assertion-failure exit is 1. A collection/launch failure does not kill a mutant.
            assertion = re.search(r'(?m)^E\s+assert\b|AssertionError', run.stdout)
            if run.returncode == 1 and 'failed' in run.stdout and assertion:
                print(f'PASS {label}: isolated mutant detected')
                passed += 1
            else:
                print(f'FAIL {label}: exit {run.returncode}\n{run.stdout}\n{run.stderr}')
    print(f'{passed}/{len(MUTATIONS)} mutants detected')
    return 0 if passed == len(MUTATIONS) else 1


if __name__ == '__main__':
    sys.exit(run())
