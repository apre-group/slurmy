"""Protocol parsing and the bundled solver adapter's command line contract."""
import _bootstrap  # noqa: F401 -- support direct unittest discovery
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import szs
from postprocessing import parse_data

ROOT = Path(__file__).resolve().parent.parent


class PostprocessingTests(unittest.TestCase):
    def test_literal_assignments_and_first_assignment(self):
        text = '''arbitrary solver output
% SZS data some_name = first
 SZS data some_name= second = "quoted", value
SZS data Status=UPPER
SZS data status=sat
SZS data empty =
SZS data _key.1-x = café
szs data ignored=wrong case
prefix SZS data ignored=prefix
SZS data 1bad=no
'''
        expected = {'some_name': 'first', 'Status': 'UPPER',
                    'status': 'sat', 'empty': '', '_key.1-x': 'café'}
        self.assertEqual(parse_data(text), expected)
        self.assertEqual(parse_data(iter(text.splitlines(True))), expected)

    def test_regular_szs_lines_and_first_wins(self):
        text = '''solver chatter
% SZS status Theorem for PUZ001+1
SZS output start CNFRefutation for PUZ001+1
SZS output end CNFRefutation for PUZ001+1
SZS data status=CounterSatisfiable
SZS status GaveUp
SZS data answer=unsat
szs status Wrong
'''
        self.assertEqual(parse_data(text), {'status': 'Theorem', 'output_start': 'CNFRefutation', 'output_end': 'CNFRefutation',
                                            'output': 'CNFRefutation', 'answer': 'unsat'})
        self.assertEqual(parse_data('SZS output end Proof\nSZS output start Model\n'),
                         {'output_end': 'Proof', 'output_start': 'Model', 'output': 'Proof'})
        # An output that was started but never ended is incomplete: no output form.
        self.assertEqual(parse_data('SZS output start Proof\n'), {'output_start': 'Proof'})
        self.assertEqual(parse_data('SZS output start Model\nSZS data output=Proof\n'),
                         {'output_start': 'Model', 'output': 'Proof'})
        self.assertEqual(parse_data('SZS data status=Satisfiable\nSZS status Theorem\n'), {'status': 'Satisfiable'})

    def test_key_length(self):
        self.assertEqual(parse_data('SZS data ' + 'a'*128 + '=yes'), {'a'*128: 'yes'})
        self.assertEqual(parse_data('SZS data ' + 'a'*129 + '=no'), {})

    def helper(self, text):
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder)/'post.log'
            log.write_text(text)
            result = subprocess.run([sys.executable, str(ROOT/'postprocessing.py'), str(log)],
                                    capture_output=True, text=True, check=True)
        return result.stdout.splitlines()

    def test_helper_five_lines_and_unknown_raw_status(self):
        raw = 'custom = "answer", café'
        lines = self.helper(f'SZS data status={raw}\nSZS data output=alien\n')
        self.assertEqual(len(lines), 5)
        self.assertEqual(json.loads(lines[0]), {'status': raw, 'output': 'alien'})
        self.assertIn('\\u00e9', lines[0])
        self.assertEqual(lines[1:], ['', '', '', raw])

    def test_helper_canonical_and_raw(self):
        self.assertEqual(self.helper('SZS data status=sat\nSZS data output=CRf')[1:],
                         ['Satisfiable', 'CNFRefutation', 'ok', 'sat'])
        self.assertEqual(self.helper('SZS data status=ASS( TMO , THM )')[1:],
                         ['Assumed(Timeout,Theorem)', '', 'no-success', 'ASS( TMO , THM )'])
        # The regular SZS form is accepted as well as SZS data assignments.
        self.assertEqual(self.helper('% SZS status Theorem for PUZ001+1\nSZS output start Proof\nSZS output end Proof\n')[1:], ['Theorem', 'Proof', 'ok', 'Theorem'])
        self.assertEqual(self.helper('% SZS status Theorem\nSZS output start Proof\n')[1:], ['Theorem', '', 'ok', 'Theorem'])

    def adapter(self, stdout, stderr='', copied=False):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            out, err = folder/'stdout', folder/'stderr'
            out.write_text(stdout)
            err.write_text(stderr)
            script = ROOT/'postprocessors/SZS.py'
            if copied:
                shutil.copy(script, folder/'SZS.py')
                shutil.copy(ROOT/'szs.py', folder/'szs.py')
                script = folder/'SZS.py'
            result = subprocess.run([sys.executable, str(script), str(out), str(err)],
                                    capture_output=True, text=True, check=True)
            return parse_data(result.stdout)

    def test_all_names_and_tlas(self):
        for name, tla in szs.STATUSES.items():
            for token in (name, tla.lower()):
                with self.subTest(token=token):
                    self.assertEqual(self.adapter(f'0.12 % SZS status {token} for problem'),
                                     {'status': name})
        for name, tla in szs.DATA_FORMS.items():
            with self.subTest(form=name):
                self.assertEqual(self.adapter(f'% SZS output start {tla} for p\n% SZS output end {tla} for p'), {'output': name})
                self.assertEqual(self.adapter(f'% SZS output start {tla} for p'), {})  # never ended: incomplete

    def test_invalid_szs_status_lines_are_ignored(self):
        started = '% SZS status Started for p\n'
        for copied in (False, True):
            self.assertEqual(self.adapter(started + '% SZS status Theorem for p\n', copied=copied), {'status': 'Theorem'})
        self.assertEqual(self.adapter(started, '% SZS status GaveUp for p\n'), {'status': 'GaveUp'})
        # With no valid status, Slurmy uses what it knows from running the solver.
        self.assertEqual(self.adapter(started), {})
        self.assertEqual(self.adapter(started + '% SZS status Assumed(Nonsense,Theorem) for p\n'), {})
        self.assertEqual(self.adapter(started, '% Termination reason: Time limit\n'), {'status': 'Timeout'})
        # The same holds for what any postprocessor prints; a custom status uses SZS data.
        self.assertEqual(self.helper(started + 'SZS status CSA\n')[1:], ['CounterSatisfiable', '', 'counter-satisfiable', 'CSA'])
        self.assertEqual(self.helper(started)[1:], ['', '', '', ''])
        self.assertEqual(parse_data('SZS data status=Started\n'), {'status': 'Started'})

    def test_smt_postprocessor(self):
        script = ROOT/'postprocessors/SMT.py'
        def run(stdout, stderr=''):
            with tempfile.TemporaryDirectory() as folder:
                out, err = Path(folder)/'out', Path(folder)/'err'
                out.write_text(stdout); err.write_text(stderr)
                result = subprocess.run([sys.executable, str(script), str(out), str(err)], capture_output=True, text=True, check=True)
                return parse_data(result.stdout)
        self.assertEqual(run('unsat\nsat\n'), {'status': 'Unsatisfiable', 'answer': 'unsat'})  # the first answer wins
        self.assertEqual(run(' sat \n'), {'status': 'Satisfiable', 'answer': 'sat'})
        self.assertEqual(run('(error "bad input")\nunknown\n'), {'status': 'Error', 'answer': 'unknown', 'error': 'bad input'})
        self.assertEqual(run('', '(error "line 3: bad")\n'), {'status': 'Error', 'error': 'line 3: bad'})
        self.assertEqual(run('sat\n(error "model not available")\n'), {'status': 'Satisfiable', 'answer': 'sat'})
        self.assertEqual(run('saturation\n'), {})

    def test_termcomp_postprocessor(self):
        script = ROOT/'postprocessors/TermComp.py'
        def run(stdout, stderr='', *options):
            with tempfile.TemporaryDirectory() as folder:
                out, err = Path(folder)/'out', Path(folder)/'err'
                out.write_text(stdout); err.write_text(stderr)
                result = subprocess.run([sys.executable, str(script), str(out), str(err), *options], capture_output=True, text=True, check=True)
                return parse_data(result.stdout)
        self.assertEqual(run('log\nYES\nNO\n'), {'status': 'Success', 'answer': 'YES', 'display': 'YES'})  # the first answer wins
        self.assertEqual(run('NO\n'), {'status': 'Success', 'answer': 'NO', 'display': 'NO'})
        self.assertEqual(run('MAYBE\n'), {'status': 'GaveUp', 'answer': 'MAYBE', 'display': 'MAYBE'})
        self.assertEqual(run('YES, it stops\n'), {})  # only a line that is exactly an answer counts
        bounds = 'WORST_CASE(Omega(n^1), O(n^2))'
        self.assertEqual(run(bounds + '\n'), {'status': 'Success', 'answer': bounds, 'lower': 'Omega(n^1)', 'upper': 'O(n^2)',
                                              'display': 'Omega(n^1), O(n^2)'})
        self.assertEqual(run('WORST_CASE(?, O(1))\n')['display'], 'O(1)')
        unknown = run('WORST_CASE(?, ?)\n')
        self.assertEqual((unknown['status'], unknown['display']), ('GaveUp', 'MAYBE'))

    def test_termcomp_certificates(self):
        script = ROOT/'postprocessors/TermComp.py'
        def run(stdout, *options):
            with tempfile.TemporaryDirectory() as folder:
                out, err = Path(folder)/'out', Path(folder)/'err'
                out.write_text(stdout); err.write_text('')
                result = subprocess.run([sys.executable, str(script), str(out), str(err), *options], capture_output=True, text=True, check=True)
                return parse_data(result.stdout)
        checked = 'YES\ncertificate verified: p\nprogram check passed: p\n'
        rejected = 'YES\np.lean:3:7: error: type mismatch\n'
        self.assertEqual(run(checked), {'status': 'Success', 'answer': 'YES', 'certified': 'yes', 'display': 'YES, certified'})
        # Without --require-certificate, a rejected certificate is shown but leaves the answer a Success.
        self.assertEqual(run(rejected), {'status': 'Success', 'answer': 'YES', 'certified': 'no', 'display': 'YES, non-certified'})
        self.assertEqual(run(rejected, '--require-certificate'),
                         {'status': 'Error', 'answer': 'YES', 'certified': 'no', 'display': 'YES, non-certified'})
        self.assertEqual(run('YES\n', '--require-certificate'),
                         {'answer': 'YES', 'certified': 'unchecked', 'display': 'YES, unchecked'})
        self.assertEqual(run('MAYBE\n', '--require-certificate')['status'], 'GaveUp')
        self.assertEqual(run('WORST_CASE(?, O(n^2))\ncannot certify this bound\n'),
                         {'status': 'Success', 'answer': 'WORST_CASE(?, O(n^2))', 'lower': '?', 'upper': 'O(n^2)',
                          'certified': 'no', 'display': 'O(n^2), non-certified'})

    def test_mixed_logs_and_qualified_status(self):
        self.assertEqual(self.adapter('% SZS status Theorem\n% SZS output start Proof\n',
                                      '0.1 % SZS status ASS( TMO , THM ) for p\n% SZS output end CRf\n'),
                         {'status': 'Theorem', 'output': 'CNFRefutation'})  # first status wins; only an ended output counts
        self.assertEqual(self.adapter('', '0.1 % SZS status ASS( TMO , THM ) for p\n% SZS output end CRf\n'),
                         {'status': 'Assumed(Timeout,Theorem)', 'output': 'CNFRefutation'})

    def test_solver_limits_and_status_precedence(self):
        for reason, status in [('Time', 'Timeout'), ('Memory', 'MemoryOut')]:
            self.assertEqual(self.adapter('', f'0.25 % Termination reason: {reason} limit\n'),
                             {'status': status})
        self.assertEqual(self.adapter('% SZS status THM\n', '% Termination reason: Time limit\n'),
                         {'status': 'Theorem'})
        self.assertEqual(self.adapter('', '% Termination reason: Memory limit\n% Termination reason: Time limit\n'),
                         {'status': 'Timeout'})

    def test_copied_runtime_import(self):
        self.assertEqual(self.adapter('% SZS status THM', copied=True), {'status': 'Theorem'})

    def test_cli_errors_are_nonzero_and_clear(self):
        for script, args in [('postprocessing.py', ['missing-log']),
                             ('postprocessors/SZS.py', ['missing-out', 'missing-err']),
                             ('postprocessors/SZS.py', []),
                             ('postprocessors/SZS.py', ['one', 'two', 'three'])]:
            result = subprocess.run([sys.executable, str(ROOT/script), *args], capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertTrue(result.stderr)
            self.assertEqual(result.stdout, '')


if __name__ == '__main__':
    unittest.main()
