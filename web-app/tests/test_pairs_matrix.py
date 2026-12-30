"""The Solver-Problem Pairs table: problems × solvers with status, CPU and wall time."""
import _bootstrap  # noqa: F401 -- support direct unittest discovery
from pathlib import Path
from types import SimpleNamespace as NS
import csv
import io
import time
import json
import unittest
from unittest.mock import Mock, patch

import slurmy_web as web
from slurmy_web.app import download_path, pair_matrix, problem_name, problem_path


def result(szs='', status='ok', cpu=1.0, wall=0.5):
    return NS(postprocess_status='', postprocess_data={}, szs_status=szs, status=status, cpu_seconds=cpu, wall_seconds=wall)


class PairsMatrixTests(unittest.TestCase):
    def matrix(self):
        pairs = [('E', '/T/B.p'), ('V', '/T/B.p'), ('E', '/T/A.p'), ('V', '/T/A.p'), ('E', '/T/C.p'), ('V', '/T/C.p')]
        tasks = {i: NS(solver=s, problem=p) for i, (s, p) in enumerate(pairs)}
        results = {0: result('Theorem'), 1: result('Theorem'), 2: result('GaveUp'),
                   3: result(status='time-limit', cpu=60, wall=60), 4: result('Satisfiable')}
        return pair_matrix(NS(tasks=tasks, results=results, call_progress={5: NS(state='running')}))

    def test_solvers_by_success_and_problems_in_workflow_order(self):
        matrix = self.matrix()
        self.assertEqual(list(zip(matrix['solvers'], matrix['success'])), [('E', 2), ('V', 1)])
        self.assertEqual([problem_name(p) for p in matrix['problems']], ['B.p', 'A.p', 'C.p'])

    def test_cells_hold_status_cpu_and_wall(self):
        cells = self.matrix()['cells']
        self.assertEqual({k: cells[('/T/A.p', s)][k] for s in ['V'] for k in ('code', 'cpu', 'wall', 'success')},
                         dict(code='TMO', cpu=60, wall=60, success=False))
        self.assertEqual(cells[('/T/B.p', 'E')]['code'], 'THM')
        self.assertEqual(cells[('/T/C.p', 'V')]['code'], 'INP')
        self.assertEqual(cells[('/T/C.p', 'V')]['state'], 'running')  # shown where finished pairs show times
        self.assertFalse(cells[('/T/C.p', 'V')]['finished']); self.assertTrue(cells[('/T/A.p', 'E')]['finished'])
        self.assertEqual(problem_name('tptp:/shared/old-TPTP/Problems/COM/COM180^1.p'), 'COM180^1.p')

    def test_section_sits_before_the_solver_problem_pairs(self):
        with patch.object(web.workflows, 'migrate_user_runs'):
            app = web.create_app()
        html = app.test_client().get('/jobs/example?host=local').text
        self.assertIn('<details id="pairs-matrix" class="panel"><summary>Solver-Problem Pairs<span class="path-info">', html)
        self.assertLess(html.index('id="pairs-matrix"'), html.index('id="remote-data"'))
        self.assertIn('Sort problems <select id="matrix-order">', html)


    def test_interrupted_pairs_are_szs_stopped(self):
        from slurmy_web.app import call_outcome
        stopped = result(status='interrupted')
        self.assertEqual(call_outcome(stopped), ('Stopped', 'controller'))
        matrix = pair_matrix(NS(tasks={0: NS(solver='V', problem='/T/A.p')}, results={0: stopped}, call_progress={}))
        self.assertEqual(matrix['cells'][('/T/A.p', 'V')]['code'], 'STP')


    def client(self, display=None):
        from slurmy_web import app as app_module
        from slurmy_web.monitor import ClusterSnapshot, JobSnapshot, TaskDefinition, ResultRecord
        job = JobSnapshot('example', '/jobs/example', time.time(), metadata={'task_count': 4, 'batch_size': 4, 'batch_count': 1})
        pairs = [('E', '/T/B+Eq.p'), ('V', '/T/B+Eq.p'), ('E', '/T/A.p'), ('V', '/T/A.p')]
        job.tasks = {i: TaskDefinition(i, solver=s, problem=p) for i, (s, p) in enumerate(pairs)}
        job.results[0] = ResultRecord(0, True, 'ok', wall_seconds=0.124, cpu_seconds=0.176, szs_status='Theorem')
        job.results[1] = ResultRecord(1, True, 'time-limit', wall_seconds=60, cpu_seconds=60)
        job.results[2] = ResultRecord(2, True, 'ok', wall_seconds=1.5, cpu_seconds=1.25, szs_status='GaveUp')
        if display is not None: job.results[0].postprocess_data = {'display': display}
        snapshot = ClusterSnapshot('testcluster', '/home/test', 'example', time.time(), [job])
        cache = Mock(); cache.get.return_value = snapshot; cache.peek.return_value = snapshot
        cache.status.return_value = dict(stale=False, updated=snapshot.fetched_epoch)
        with patch.object(app_module, 'SnapshotCache', return_value=cache), patch.object(app_module.workflows, 'migrate_user_runs'):
            app = app_module.create_app()
        app.config['COLLECTOR'] = Mock(side_effect=AssertionError('reuse the snapshot'))
        return app.test_client()

    def test_web_pages_are_written_with_embedded_data(self):
        import json, re, tempfile
        from slurmy_web import app as app_module
        client = self.client()
        with client.session_transaction() as session:
            session['csrf'] = 'test'
        with tempfile.TemporaryDirectory() as folder, patch.object(app_module, 'REPO', Path(folder)):
            response = client.post('/api/jobs/example/web-pages?host=testcluster', json={}, headers={'X-CSRF-Token': 'test'})
            self.assertEqual(response.status_code, 200)
            # The job's display name, without a date.
            directory, = (Path(folder) / 'job-results' / 'web-pages').glob('Slurmy')
            self.assertEqual(sorted(path.name for path in directory.iterdir()), ['index.html', 'solver-problem-pairs-table.html', 'solver-results-summary.html'])
            def embedded(name):
                html = (directory / name).read_text()
                return json.loads(re.search(r'<script id="page-data" type="application/json">(.*?)</script>', html, re.S).group(1))
            import stat
            self.assertEqual({stat.S_IMODE((directory / name).stat().st_mode) for name in ('index.html', 'solver-results-summary.html', 'solver-problem-pairs-table.html')}, {0o644})
            self.assertEqual(stat.S_IMODE(directory.stat().st_mode), 0o755)
            meta = lambda name: re.search(f'<meta name="{name}" content="([^"]+)">', (directory / 'index.html').read_text()).group(1)
            first_changed, first_saved = meta('slurmy-changed'), meta('slurmy-saved')
            time.sleep(0.01)
            client.post('/api/jobs/example/web-pages?host=testcluster', json={}, headers={'X-CSRF-Token': 'test'})
            self.assertEqual(meta('slurmy-changed'), first_changed)  # same data: "last changed" is kept
            self.assertNotEqual(meta('slurmy-saved'), first_saved)
            summary = embedded('solver-results-summary.html')
            self.assertEqual(summary['solvers'], ['E', 'V'])
            self.assertIn('THM (solver)', [status['short'] for status in summary['statuses']])
            pairs = embedded('solver-problem-pairs-table.html')
            self.assertEqual([problem['name'] for problem in pairs['problems']], ['B+Eq.p', 'A.p'])
            first = pairs['rows'][0][pairs['solvers'].index('E')]
            self.assertEqual((pairs['kinds'][first[0]]['code'], first[1], first[2]), ('THM', 0.176, 0.124))

    def test_display_text_is_in_the_table_the_csv_and_the_web_page(self):
        import re, tempfile
        from slurmy_web import app as app_module
        client = self.client(display='  O(n^2)' + 'x' * 100)
        shown = ('O(n^2)' + 'x' * 100)[:60]
        csv_rows = lambda client: list(csv.reader(io.StringIO(client.get('/api/jobs/example/matrix.csv?host=testcluster').get_data(as_text=True))))
        rows = csv_rows(client)
        self.assertEqual(rows[0], ['Problem', 'Path', 'E status', 'E display', 'E CPU (s)', 'E WC (s)', 'V status', 'V display', 'V CPU (s)', 'V WC (s)'])
        self.assertEqual({len(row) for row in rows}, {10})
        entry = next(row for row in rows if row[0] == 'B+Eq.p')
        self.assertEqual(entry[2:], ['THM', shown, '0.176', '0.124', 'TMO', '', '60', '60'])
        self.assertNotIn('E display', csv_rows(self.client())[0])  # no column unless a postprocessor reported one
        with client.session_transaction() as session:
            session['csrf'] = 'test'
        with tempfile.TemporaryDirectory() as folder, patch.object(app_module, 'REPO', Path(folder)):
            client.post('/api/jobs/example/web-pages?host=testcluster', json={}, headers={'X-CSRF-Token': 'test'})
            html = next(Path(folder).rglob('solver-problem-pairs-table.html')).read_text()
        pairs = json.loads(re.search(r'<script id="page-data" type="application/json">(.*?)</script>', html, re.S).group(1))
        solvers = pairs['solvers']
        self.assertEqual(pairs['rows'][0][solvers.index('E')][3], shown)
        self.assertEqual(len(pairs['rows'][0][solvers.index('V')]), 3)

    def test_publish_command_runs_in_the_web_pages_folder(self):
        import tempfile
        from slurmy_web import app as app_module
        client = self.client()
        with client.session_transaction() as session:
            session['csrf'] = 'test'
        post = lambda path, body: client.post(f'/api/jobs/example/{path}?host=testcluster', json=body, headers={'X-CSRF-Token': 'test'})
        with tempfile.TemporaryDirectory() as folder, patch.object(app_module, 'REPO', Path(folder)), patch.object(app_module, 'STATE', Path(folder) / 'state'), patch.dict('os.environ', {'SHELL': '/bin/sh'}):
            # Publishing exports the pages from the latest results first, even without a download.
            target = Path(folder) / 'published'
            result = post('web-pages/publish', {'command': f'mkdir -p {target} && cp * {target} && echo copied', 'repeat': 0}).get_json()
            self.assertEqual((result['ok'], result['code'], result['output'].strip(), result['repeating']), (True, 0, 'copied', None))
            self.assertEqual(sorted(path.name for path in target.iterdir()), ['index.html', 'solver-problem-pairs-table.html', 'solver-results-summary.html'])
            # The command is kept on disk for the workflow's (here: the job's) next downloads, also after a restart.
            self.assertEqual(post('web-pages', {}).get_json()['publish_command'], f'mkdir -p {target} && cp * {target} && echo copied')
            failed = post('web-pages/publish', {'command': 'echo no route to host >&2; exit 3'}).get_json()
            self.assertEqual((failed['ok'], failed['code'], failed['output'].strip()), (False, 3, 'no route to host'))
            self.assertEqual(post('web-pages/publish', {'command': ' '}).status_code, 400)
            self.assertEqual(post('web-pages/publish', {'command': 'true', 'repeat': 30}).status_code, 400)  # at least 60 s
            # The example job is not running, so a repeat is not scheduled.
            self.assertIsNone(post('web-pages/publish', {'command': 'true', 'repeat': 60}).get_json()['repeating'])
            # The repeat time is remembered with the command, for the workflow's next jobs too.
            saved = post('web-pages', {}).get_json()
            self.assertEqual((saved['publish_command'], saved['publish_repeat']), ('true', 60))
            # Older saved settings hold only the command.
            stored = Path(folder) / 'state' / 'publish-commands.json'
            stored.write_text(json.dumps({key: 'echo old' for key in json.loads(stored.read_text())}))
            saved = post('web-pages', {}).get_json()
            self.assertEqual((saved['publish_command'], saved['publish_repeat']), ('echo old', 0))

    def test_sort_order_is_remembered_per_workflow_and_used_by_saved_pages(self):
        import tempfile, re
        from slurmy_web import app as app_module
        client = self.client()
        with client.session_transaction() as session:
            session['csrf'] = 'test'
        post = lambda path, body: client.post(f'/api/jobs/example/{path}?host=testcluster', json=body, headers={'X-CSRF-Token': 'test'})
        with tempfile.TemporaryDirectory() as folder, patch.object(app_module, 'REPO', Path(folder)), patch.object(app_module, 'STATE', Path(folder) / 'state'):
            self.assertEqual(client.get('/api/jobs/example?host=testcluster').get_json()['view'], {})
            # Changes are merged; unknown keys and values are dropped.
            post('view', {'summarySort': {'status': '["Theorem", "solver"]', 'direction': 'desc'}, 'matrixTie': 'wall', 'bogus': 1})
            post('view', {'matrixSolvers': 'name', 'matrixProblems': 'sideways', 'summaryTie': 'wall'})
            expected = {'summarySort': {'status': '["Theorem", "solver"]', 'direction': 'desc'}, 'matrixTie': 'wall', 'matrixSolvers': 'name', 'summaryTie': 'wall'}
            self.assertEqual(client.get('/api/jobs/example?host=testcluster').get_json()['view'], expected)
            # The saved web pages start sorted the same way.
            result = post('web-pages', {}).get_json()
            for page in ('solver-results-summary.html', 'solver-problem-pairs-table.html'):
                html = (Path(result['directory']) / page).read_text()
                data = json.loads(re.search(r'<script id="page-data" type="application/json">(.*?)</script>', html, re.S).group(1))
                self.assertEqual(data['view'], expected)

    def test_repeated_publishing_runs_until_the_job_finishes(self):
        import tempfile, time as clock
        from unittest.mock import PropertyMock
        from slurmy_web import app as app_module
        from slurmy_web.monitor import JobSnapshot
        client = self.client()
        with client.session_transaction() as session:
            session['csrf'] = 'test'
        post = lambda path, body: client.post(f'/api/jobs/example/{path}?host=testcluster', json=body, headers={'X-CSRF-Token': 'test'})
        states = ['RUNNING']
        with tempfile.TemporaryDirectory() as folder, patch.object(app_module, 'REPO', Path(folder)), patch.object(app_module, 'STATE', Path(folder) / 'state'), patch.dict('os.environ', {'SHELL': '/bin/sh'}), \
                patch.object(JobSnapshot, 'state', new_callable=PropertyMock, side_effect=lambda: states[0]):
            post('web-pages', {})
            log = Path(folder) / 'log'
            started = post('web-pages/publish', {'command': f'echo run >> {log}', 'repeat': 60}).get_json()
            self.assertEqual(started['repeating']['interval'], 60)
            self.assertEqual(client.get('/api/jobs/example?host=testcluster').get_json()['publishing']['interval'], 60)
            publishers = client.application.config['PUBLISHERS']
            entry = publishers[('testcluster', 'example')]
            entry['next'] = clock.time()  # the automatic round is due now
            for _ in range(50):
                if log.read_text().count('run') >= 2: break
                clock.sleep(0.1)
            self.assertEqual(log.read_text().count('run'), 2)  # the manual publish and one automatic round
            states[0] = 'DONE'  # the next round publishes the finished job and ends the schedule
            entry['next'] = clock.time()
            for _ in range(50):
                if ('testcluster', 'example') not in publishers: break
                clock.sleep(0.1)
            self.assertNotIn(('testcluster', 'example'), publishers)
            self.assertEqual(log.read_text().count('run'), 3)
            pages, = (Path(folder) / 'job-results' / 'web-pages').glob('Slurmy')
            self.assertIn('Job finished', (pages / 'index.html').read_text())
            # A new schedule can be stopped from the job page.
            states[0] = 'RUNNING'
            post('web-pages/publish', {'command': 'true', 'repeat': 120})
            self.assertTrue(post('web-pages/stop', {}).get_json()['stopped'])
            self.assertNotIn(('testcluster', 'example'), publishers)

    def test_job_data_reports_solver_and_problem_counts(self):
        data = self.client().get('/api/jobs/example?host=testcluster').json
        self.assertEqual((data['solver_count'], data['problem_count']), (2, 2))

    def test_matrix_csv_has_every_problem_in_the_chosen_order(self):
        client = self.client()
        response = client.get('/api/jobs/example/matrix.csv?host=testcluster&order=name')
        self.assertEqual(response.status_code, 200)
        self.assertIn('attachment; filename="example-solver-problem-pairs.csv"', response.headers['Content-Disposition'])
        rows = list(csv.reader(io.StringIO(response.get_data(as_text=True))))
        self.assertEqual(rows[0], ['Problem', 'Path', 'E status', 'E CPU (s)', 'E WC (s)', 'V status', 'V CPU (s)', 'V WC (s)'])
        self.assertEqual(rows[1], ['Summary', 'Successes/NoSuccesses/problems', '1/1/2', '', '', '0/1/2', '', ''])
        self.assertEqual(rows[2], ['Success CPU/WC', 'Average CPU and WC seconds of successful pairs', '', '0.176', '0.124', '', '', ''])
        self.assertEqual(rows[3], ['A.p', '/T/A.p', 'GUP', '1.25', '1.5', 'INP', '', ''])
        self.assertEqual(rows[4], ['B+Eq.p', '/T/B+Eq.p', 'THM', '0.176', '0.124', 'TMO', '60', '60'])

    def test_one_pair_row_for_the_output_overlay(self):
        data = self.client().get('/api/jobs/example/tasks/0?host=testcluster').get_json()
        self.assertEqual((data['id'], data['solver'], data['state']), (0, 'E', 'Theorem'))
        self.assertEqual(self.client().get('/api/jobs/example/tasks/99?host=testcluster').status_code, 404)


    def test_selected_statuses_filter_the_table_and_csv(self):
        client = self.client()
        data = client.get('/api/jobs/example/matrix?host=testcluster&outcome=Time+limit&origin=resource+limiter').get_json()
        self.assertEqual([row['name'] for row in data['rows']], ['B+Eq.p'])
        self.assertEqual((data['total_problems'], data['all_problems']), (1, 2))
        self.assertEqual(data['rows'][0]['cells'][1]['outcome'], ['Time limit', 'resource limiter'])
        both = client.get('/api/jobs/example/matrix?host=testcluster&outcome=GaveUp&origin=solver&outcome=Theorem&origin=solver').get_json()
        self.assertEqual(both['total_problems'], 2)
        rows = list(csv.reader(io.StringIO(client.get('/api/jobs/example/matrix.csv?host=testcluster&outcome=GaveUp&origin=solver').get_data(as_text=True))))
        self.assertEqual([row[0] for row in rows[3:]], ['A.p'])


    def test_summary_counts_only_selected_statuses_of_the_displayed_problems(self):
        client = self.client()
        query = 'host=testcluster&outcome=Theorem&origin=solver&outcome=Time+limit&origin=resource+limiter'
        data = client.get('/api/jobs/example/matrix?' + query).get_json()
        self.assertEqual(data['summary'], [dict(success=1, no_success=0, problems=1, success_cpu=0.176, success_wall=0.124),
                                           dict(success=0, no_success=1, problems=1, success_cpu=None, success_wall=None)])
        rows = list(csv.reader(io.StringIO(client.get('/api/jobs/example/matrix.csv?' + query).get_data(as_text=True))))
        self.assertEqual(rows[1][2:], ['1/0/1', '', '', '0/1/1', '', ''])
        one = client.get('/api/jobs/example/matrix?host=testcluster&outcome=GaveUp&origin=solver').get_json()  # only A.p
        self.assertEqual([(item['success'], item['no_success'], item['problems']) for item in one['summary']], [(0, 1, 1), (0, 0, 1)])
        unfiltered = client.get('/api/jobs/example/matrix?host=testcluster').get_json()
        self.assertEqual(unfiltered['summary'], [dict(success=1, no_success=1, problems=2, success_cpu=0.176, success_wall=0.124),
                                                 dict(success=0, no_success=1, problems=2, success_cpu=None, success_wall=None)])


    def test_selected_solvers_limit_the_columns(self):
        client = self.client()
        data = client.get('/api/jobs/example/matrix?host=testcluster&solver=V').get_json()
        self.assertEqual((data['solvers'], data['all_solvers']), (['V'], 2))
        self.assertEqual([len(row['cells']) for row in data['rows']], [1, 1])
        self.assertEqual(data['summary'], [dict(success=0, no_success=1, problems=2, success_cpu=None, success_wall=None)])
        # statuses are matched only in the chosen solvers' columns: GaveUp is E's, so nothing matches for V
        self.assertEqual(client.get('/api/jobs/example/matrix?host=testcluster&solver=V&outcome=GaveUp&origin=solver').get_json()['total_problems'], 0)
        rows = list(csv.reader(io.StringIO(client.get('/api/jobs/example/matrix.csv?host=testcluster&solver=V').get_data(as_text=True))))
        self.assertEqual(rows[0], ['Problem', 'Path', 'V status', 'V CPU (s)', 'V WC (s)'])


    def test_search_finds_problems_by_name_or_path(self):
        client = self.client()
        data = client.get('/api/jobs/example/matrix?host=testcluster&search=eq').get_json()
        self.assertEqual([row['name'] for row in data['rows']], ['B+Eq.p'])
        self.assertEqual((data['total_problems'], data['all_problems']), (1, 2))
        # the directory matches too, so every problem under /T/ is found
        self.assertEqual(client.get('/api/jobs/example/matrix?host=testcluster&search=/t/').get_json()['total_problems'], 2)
        # the Summary is of the problems found
        self.assertEqual([(item['success'], item['no_success'], item['problems']) for item in data['summary']], [(1, 0, 1), (0, 1, 1)])
        # combined with a status filter: A.p has GaveUp but does not match the search
        self.assertEqual(client.get('/api/jobs/example/matrix?host=testcluster&search=eq&outcome=GaveUp&origin=solver').get_json()['total_problems'], 0)
        rows = list(csv.reader(io.StringIO(client.get('/api/jobs/example/matrix.csv?host=testcluster&search=A.p').get_data(as_text=True))))
        self.assertEqual([row[0] for row in rows[3:]], ['A.p'])
        self.assertEqual(client.get('/api/jobs/example/matrix?host=testcluster&search=' + 'x' * 501).status_code, 400)
        html = client.get('/jobs/example?host=testcluster').text
        self.assertIn('id="matrix-search"', html)
        self.assertIn('>Show full paths</button>', html)

    def test_solver_orders_of_the_workflow_editor(self):
        from slurmy_web import app as app_module
        from slurmy_web.monitor import TaskDefinition, used_solvers
        self.assertEqual(used_solvers({'inputs': [dict(kind='data', solver='E', field='a'), dict(kind='stdout', solver='E'), dict(kind='stdout', solver='V')]}), ('E', 'V'))
        names = [('Check', ('E---3.10', 'Vampire')), ('Zebra', ()), ('E---3.10', ()), ('Vampire', ()), ('E---3.5', ())]
        tasks = {i: TaskDefinition(i, solver=name, problem='/T/A.p', uses=uses) for i, (name, uses) in enumerate(names)}
        matrix = pair_matrix(NS(tasks=tasks, results={1: result('Theorem')}, call_progress={}))
        app = app_module.Flask('test')
        def order(columns):
            with app.test_request_context(f'/?columns={columns}'):
                return app_module.ordered_solvers(matrix)
        self.assertEqual(order('added'), [name for name, _ in names])
        self.assertEqual(order('name'), ['Check', 'E---3.5', 'E---3.10', 'Vampire', 'Zebra'])
        self.assertEqual(order('dependency-name'), ['E---3.5', 'E---3.10', 'Vampire', 'Check', 'Zebra'])
        self.assertEqual(order('dependency-added'), ['Zebra', 'E---3.10', 'Vampire', 'Check', 'E---3.5'])
        self.assertEqual(order('successes')[0], 'Zebra')

    def test_cluster_problems_are_recognised_as_jobs_record_them(self):
        from slurmy_web.monitor import TaskDefinition
        # A job's manifest has the plain path, and "remote_problem": true for one on the cluster.
        tasks = {0: TaskDefinition(0, solver='E', problem='/share/A.p', remote_problem=True), 1: TaskDefinition(1, solver='E', problem='/share/A.p')}
        matrix = pair_matrix(NS(tasks=tasks, results={0: result('Theorem')}, call_progress={}))
        self.assertEqual([problem_path(path) for path in matrix['problems']], ['cluster:/share/A.p', 'local:/share/A.p'])
        self.assertEqual([download_path(path) for path in matrix['problems']], ['cluster:/share/A.p', '/share/A.p'])
        self.assertEqual([problem_name(path) for path in matrix['problems']], ['A.p', 'A.p'])

    def test_problem_paths_say_where_the_problem_is(self):
        from slurmy import REPO
        self.assertEqual(problem_path('tptp:/home/me/TPTP/A.p'), 'cluster:/home/me/TPTP/A.p')
        self.assertEqual(problem_path('/home/me/TPTP/A.p'), 'local:/home/me/TPTP/A.p')
        self.assertEqual(problem_path(f'{REPO}/problems/A.p'), 'slurmy:problems/A.p')
        client = self.client()
        self.assertEqual({row['problem'] for row in client.get('/api/jobs/example/matrix?host=testcluster').get_json()['rows']},
                         {'local:/T/B+Eq.p', 'local:/T/A.p'})
        self.assertEqual(client.get('/api/jobs/example/matrix?host=testcluster&search=local:/t/a').get_json()['total_problems'], 1)
        rows = list(csv.reader(io.StringIO(client.get('/api/jobs/example/matrix.csv?host=testcluster&search=A.p').get_data(as_text=True))))
        self.assertEqual(rows[3][:2], ['A.p', '/T/A.p'])  # downloads have full paths
        self.assertEqual(download_path('tptp:/home/me/TPTP/A.p'), 'cluster:/home/me/TPTP/A.p')
        self.assertEqual(download_path(f'{REPO}/problems/A.p'), f'{REPO}/problems/A.p')


if __name__ == '__main__':
    unittest.main()
