import json
import importlib.util
import zipfile
from datetime import timedelta
from io import BytesIO, StringIO
from pathlib import Path
from unittest import skipUnless
from urllib.error import HTTPError, URLError
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import SimpleTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import RefreshToken
from .models import (
	Assessment,
	AssessmentProblem,
	CodeSubmission,
	DSASheet,
	DSASheetProblem,
	Pattern,
	Problem,
	ProblemTestCase,
	ReviewEvent,
	UserProblem,
	UserProblemProgress,
)
from .services import generate_milestone_assessments, generate_weekly_assessment
from .sm2 import calculate_next_review
from .integrations import parse_leetcode_url
from .execution import (
	ExecutionProviderConfigurationError,
	ExecutionProviderError,
	ExecutionProviderRateLimitError,
	_provider_request,
	build_runner_source,
	execute_python_tests,
)
from .sheet_imports import SheetImportError, parse_sheet_upload


class PatternExplorerApiTests(APITestCase):
	def test_pattern_list_returns_pattern_metadata_and_counts(self):
		pattern = Pattern.objects.create(
			p_name='Pattern Explorer Endpoint Test',
			category='Test Patterns',
		)
		problem = Problem.objects.create(
			title='Pattern Explorer Endpoint Problem',
			leetcode_id=2147483000,
			link='https://leetcode.com/problems/pattern-explorer-endpoint-problem/',
			difficulty='Easy',
		)
		problem.patterns.add(pattern)

		response = self.client.get('/api/patterns/')

		self.assertEqual(response.status_code, 200)
		pattern_data = next(item for item in response.json() if item['id'] == pattern.id)
		self.assertEqual(pattern_data['name'], pattern.p_name)
		self.assertEqual(pattern_data['total_questions'], 1)
		self.assertEqual(pattern_data['difficulty_distribution'], {'Easy': 1})


class CodeEditorApiTests(APITestCase):
	def setUp(self):
		self.user = get_user_model().objects.create_user(username='editor-user', password='secure-password-123')
		self.other_user = get_user_model().objects.create_user(username='other-editor-user', password='secure-password-123')
		self.problem = Problem.objects.create(
			title='Editor API test problem',
			leetcode_id=2147482999,
			link='https://leetcode.com/problems/editor-api-test-problem/',
			difficulty='Easy',
			starter_code='class Solution:\n    def solve(self, value):\n        pass\n',
			execution_config={
				'mode': 'function',
				'class_name': 'Solution',
				'function_name': 'solve',
				'parameters': ['value'],
				'tree_argument_indexes': [],
			},
		)
		ProblemTestCase.objects.create(
			problem=self.problem,
			input_data=[1],
			expected_output=1,
			case_type=ProblemTestCase.CaseType.SAMPLE,
			order=1,
			name='Visible sample 1',
		)
		ProblemTestCase.objects.create(
			problem=self.problem,
			input_data=[2],
			expected_output=2,
			case_type=ProblemTestCase.CaseType.SAMPLE,
			order=2,
			name='Visible sample 2',
		)
		ProblemTestCase.objects.create(
			problem=self.problem,
			input_data=['hidden-secret-input'],
			expected_output='hidden-secret-output',
			case_type=ProblemTestCase.CaseType.HIDDEN,
			order=3,
			name='Private case',
		)
		self.client.force_authenticate(self.user)

	def test_editor_response_contains_samples_but_never_hidden_test_data(self):
		response = self.client.get(f'/api/problems/{self.problem.id}/editor/')

		self.assertEqual(response.status_code, 200)
		payload = json.dumps(response.json())
		self.assertIn('Visible sample 1', payload)
		self.assertNotIn('hidden-secret-input', payload)
		self.assertNotIn('hidden-secret-output', payload)
		self.assertTrue(response.json()['submission_ready'])

	def test_submissions_are_scoped_to_the_authenticated_owner(self):
		submission = CodeSubmission.objects.create(
			user=self.user,
			problem=self.problem,
			source_code='print("private")',
			mode=CodeSubmission.Mode.SUBMIT,
			status=CodeSubmission.Status.ACCEPTED,
		)
		self.client.force_authenticate(self.other_user)

		response = self.client.get(f'/api/problems/{self.problem.id}/submissions/')

		self.assertEqual(response.status_code, 200)
		self.assertEqual(response.json(), [])
		self.assertEqual(CodeSubmission.objects.get(pk=submission.pk).user, self.user)

	def test_submit_requires_the_minimum_sample_and_hidden_cases(self):
		self.problem.test_cases.filter(case_type=ProblemTestCase.CaseType.HIDDEN).delete()

		response = self.client.post(
			f'/api/problems/{self.problem.id}/submit/',
			{'code': 'class Solution:\n    def solve(self, value):\n        return value'},
			format='json',
		)

		self.assertEqual(response.status_code, 409)
		self.assertIn('not ready for submission', response.json()['detail'])

	@override_settings(ONLINECOMPILER_API_KEY='')
	def test_runner_reports_missing_provider_configuration(self):
		response = self.client.post(
			f'/api/problems/{self.problem.id}/run/',
			{'code': 'class Solution:\n    def solve(self, value):\n        return value'},
			format='json',
		)

		self.assertEqual(response.status_code, 503)
		self.assertIn('ONLINECOMPILER_API_KEY', response.json()['detail'])

	@patch('revise.views.execute_python_tests')
	def test_sample_run_is_not_reported_as_full_acceptance(self, execute_python_tests):
		execute_python_tests.return_value = [
			{'status': 'accepted', 'output': '__RECALLDSA_RESULT__:{"result":1}', 'runtime_ms': 1, 'memory_kb': 512},
			{'status': 'accepted', 'output': '__RECALLDSA_RESULT__:{"result":2}', 'runtime_ms': 1, 'memory_kb': 512},
		]

		response = self.client.post(
			f'/api/problems/{self.problem.id}/run/',
			{'code': 'class Solution: pass'},
			format='json',
		)

		self.assertEqual(response.status_code, 200)
		self.assertEqual(response.json()['status'], CodeSubmission.Status.SAMPLES_PASSED)
		self.assertFalse(response.json()['all_passed'])

	@patch('revise.views.execute_python_tests')
	def test_accepted_submission_marks_tracker_solved_without_changing_review_fields(self, execute_python_tests):
		execute_python_tests.return_value = [
			{'status': 'accepted', 'output': '__RECALLDSA_RESULT__:{"result":1}', 'runtime_ms': 1, 'memory_kb': 512},
			{'status': 'accepted', 'output': '__RECALLDSA_RESULT__:{"result":2}', 'runtime_ms': 1, 'memory_kb': 512},
			{'status': 'accepted', 'output': '', 'runtime_ms': 1, 'memory_kb': 512},
		]

		response = self.client.post(
			f'/api/problems/{self.problem.id}/submit/',
			{'code': 'class Solution: pass'},
			format='json',
		)

		self.assertEqual(response.status_code, 200)
		self.assertTrue(response.json()['all_passed'])
		self.assertNotIn('hidden-secret-output', json.dumps(response.json()))
		progress = UserProblem.objects.get(user=self.user, problem=self.problem)
		self.assertTrue(progress.solved)
		self.assertEqual(progress.revision_count, 0)
		self.assertIsNone(progress.confidence)
		self.assertIsNone(progress.next_revision)

	@override_settings(ONLINECOMPILER_API_KEY='test-onlinecompiler-key')
	@patch('revise.execution.urlopen')
	def test_onlinecompiler_run_tests_request_uses_backend_auth_and_python_314(self, provider_request):
		provider_request.return_value = BytesIO(json.dumps({
			'verdict': 'accepted',
			'tests': [{
				'verdict': 'accepted',
				'hidden': False,
				'output': '__RECALLDSA_RESULT__:{"result":1}',
				'error': '',
				'time': '0.01',
				'memory': '1024',
			}],
		}).encode())

		results = execute_python_tests(
			'class Solution:\n    def solve(self, value):\n        return value',
			self.problem.execution_config,
			[{'input_data': [1], 'expected_output': 1, 'is_hidden': False}],
		)

		request = provider_request.call_args.args[0]
		payload = json.loads(request.data.decode())
		self.assertEqual(request.full_url, 'https://api.onlinecompiler.io/api/run-tests/')
		self.assertEqual(request.get_header('Authorization'), 'test-onlinecompiler-key')
		self.assertEqual(payload['compiler'], 'python-3.14')
		self.assertEqual(payload['tests'][0]['input'], '[1]')
		self.assertEqual(
			payload['tests'][0]['expected_output'],
			'__RECALLDSA_RESULT__:{"result":1}\n',
		)
		self.assertEqual(results[0]['status'], 'accepted')

	def test_judged_syntax_error_preserves_visible_line_details(self):
		from .views import _run_judged_case

		outcome = _run_judged_case(
			self.problem,
			{
				'status': 'runtime_error',
				'output': '__RECALLDSA_RESULT__:{"error":{"type":"SyntaxError","message":"invalid syntax","line":2}}\n',
				'error': '',
				'runtime_ms': 4,
				'memory_kb': 2048,
			},
			expected_output=1,
		)

		self.assertEqual(outcome['status'], 'syntax_error')
		self.assertEqual(outcome['error']['line'], 2)

	def test_hidden_judging_failure_redacts_provider_output(self):
		from .views import _run_judged_case

		outcome = _run_judged_case(
			self.problem,
			{
				'status': 'wrong_answer',
				'output': '',
				'error': '',
				'runtime_ms': None,
				'memory_kb': None,
			},
			expected_output='hidden-secret-output',
			is_hidden=True,
		)

		self.assertEqual(outcome['status'], 'wrong_answer')
		self.assertNotIn('hidden-secret-output', json.dumps(outcome))

	@override_settings(ONLINECOMPILER_API_KEY='test-onlinecompiler-key')
	@patch('revise.execution.urlopen')
	def test_provider_unauthorized_error_is_reported_as_configuration_error(self, provider_request):
		provider_request.side_effect = HTTPError(
			'https://api.onlinecompiler.io/api/run-code-sync/',
			404,
			'Invalid API key',
			{'Content-Type': 'application/json'},
			None,
		)

		with self.assertRaises(ExecutionProviderConfigurationError):
			_provider_request('/api/run-code-sync/', {}, timeout=10)

	@override_settings(ONLINECOMPILER_API_KEY='test-onlinecompiler-key')
	@patch('revise.execution.urlopen', side_effect=URLError('connection refused'))
	def test_provider_downtime_is_reported_as_execution_error(self, provider_request):
		with self.assertRaises(ExecutionProviderError):
			_provider_request('/api/run-code-sync/', {}, timeout=10)

	@override_settings(ONLINECOMPILER_API_KEY='test-onlinecompiler-key')
	@patch('revise.execution.urlopen')
	def test_provider_rate_limit_preserves_retry_after(self, provider_request):
		provider_request.side_effect = HTTPError(
			'https://api.onlinecompiler.io/api/run-code-sync/',
			429,
			'Rate limited',
			{'Retry-After': '12'},
			None,
		)

		with self.assertRaises(ExecutionProviderRateLimitError) as raised:
			_provider_request('/api/run-code-sync/', {}, timeout=10)

		self.assertEqual(raised.exception.retry_after, 12)

	@patch('revise.views.execute_python_tests', side_effect=ExecutionProviderRateLimitError('Rate limited.', 12))
	def test_rate_limited_run_returns_retry_after_to_editor(self, execute_python_tests):
		response = self.client.post(
			f'/api/problems/{self.problem.id}/run/',
			{'code': 'class Solution: pass'},
			format='json',
		)

		self.assertEqual(response.status_code, 429)
		self.assertEqual(response['Retry-After'], '12')

	@patch('revise.views.execute_python')
	def test_custom_execution_does_not_claim_acceptance(self, execute_python):
		execute_python.return_value = {
			'status': 'completed',
			'stdout': '__RECALLDSA_RESULT__:{"result":1}',
			'runtime_ms': 1,
			'memory_kb': 512,
		}

		response = self.client.post(
			f'/api/problems/{self.problem.id}/custom-run/',
			{'code': 'class Solution: pass', 'input_data': '[1]'},
			format='json',
		)

		self.assertEqual(response.status_code, 200)
		self.assertEqual(response.json()['status'], CodeSubmission.Status.EXECUTED)
		self.assertFalse(response.json()['all_passed'])
		self.assertEqual(response.json()['results'][0]['your_output'], 1)

	def test_runner_source_is_valid_python_without_executing_submission_locally(self):
		runner_source = build_runner_source(
			'class Solution:\n    def solve(self, value):\n        return value',
			self.problem.execution_config,
		)

		compile(runner_source, '<judge0-runner>', 'exec')

	@patch('revise.views.execute_python')
	def test_hidden_runtime_error_does_not_expose_exception_input(self, execute_python):
		from .views import _run_execution_case

		execute_python.return_value = {
			'status': 'completed',
			'stdout': '__RECALLDSA_RESULT__:{"error":{"type":"ValueError","message":"hidden-secret-input","line":4}}',
			'runtime_ms': 10,
			'memory_kb': 1024,
		}

		outcome = _run_execution_case(
			self.problem,
			'class Solution: pass',
			['hidden-secret-input'],
			is_hidden=True,
		)

		self.assertEqual(outcome['status'], 'runtime_error')
		self.assertNotIn('hidden-secret-input', json.dumps(outcome))

	def test_problem_execution_seed_is_idempotent(self):
		call_command('seed_problem_execution', stdout=StringIO())
		call_command('seed_problem_execution', stdout=StringIO())

		for leetcode_id in (230, 704, 3):
			problem = Problem.objects.get(leetcode_id=leetcode_id)
			self.assertTrue(problem.starter_code)
			self.assertEqual(problem.test_cases.count(), 3)


class RevisionSheetGenerationTests(APITestCase):
	def setUp(self):
		cache.clear()
		self.user = get_user_model().objects.create_user(
			username='revision-sheet-user',
			password='secure-password-123',
		)
		self.client.force_authenticate(self.user)
		self.problems = [
			Problem.objects.create(
				title=f'Problem {number}',
				leetcode_id=number,
				link=f'https://leetcode.com/problems/problem-{number}/',
				difficulty='Easy',
				description=f'<p>Description for problem {number}.</p>',
			)
			for number in (101, 102, 103, 104, 105, 106)
		]
		for problem in self.problems[:5]:
			UserProblemProgress.objects.create(user=self.user, problem=problem)

	def test_rejects_more_than_five_selected_problems(self):
		response = self.client.post(
			'/api/problems/revision-sheet/',
			{'problem_ids': [problem.id for problem in self.problems]},
			format='json',
		)

		self.assertEqual(response.status_code, 400)
		self.assertIn('1 and 5', response.json()['detail'])

	def test_rejects_duplicate_and_untracked_problem_ids(self):
		duplicate_response = self.client.post(
			'/api/problems/revision-sheet/',
			{'problem_ids': [self.problems[0].id, self.problems[0].id]},
			format='json',
		)
		untracked_response = self.client.post(
			'/api/problems/revision-sheet/',
			{'problem_ids': [self.problems[5].id]},
			format='json',
		)

		self.assertEqual(duplicate_response.status_code, 400)
		self.assertEqual(untracked_response.status_code, 400)

	@patch('revise.views.generate_revision_sheet_content')
	def test_generates_only_selected_problems_in_requested_order(self, generate_content):
		generate_content.return_value = [{'problem_id': self.problems[1].id}]

		response = self.client.post(
			'/api/problems/revision-sheet/',
			{'problem_ids': [self.problems[1].id]},
			format='json',
		)

		self.assertEqual(response.status_code, 200)
		self.assertEqual(response.json()['problems'], generate_content.return_value)
		self.assertEqual(generate_content.call_args.args[0][0]['id'], self.problems[1].id)
		self.assertEqual(generate_content.call_args.args[0][0]['description'], '<p>Description for problem 102.</p>')

	@patch.dict('os.environ', {
		'OLLAMA_BASE_URL': 'http://localhost:11434',
		'OLLAMA_MODEL': 'qwen2.5-coder:1.5b',
	})
	@patch('revise.integrations.urlopen')
	def test_ollama_response_contains_two_test_cases(self, urlopen_mock):
		from .integrations import generate_revision_sheet_content

		ollama_payload = {
			'message': {
				'content': (
					'{"problems":[{"problem_id":1,"python_solution":"class Solution: pass",'
					'"explanation":"Use the required algorithm.",'
					'"test_cases":[{"input":"[1]","expected_output":"1"},'
					'{"input":"[2]","expected_output":"2"}]}]}'
				),
			},
		}
		urlopen_mock.return_value.__enter__.return_value.read.return_value = json.dumps(ollama_payload).encode()

		result = generate_revision_sheet_content([{
			'id': 1,
			'title': 'Example',
			'leetcode_id': 1,
			'difficulty': 'Easy',
			'description': '<p>Example statement.</p>',
		}])

		self.assertEqual(len(result[0]['test_cases']), 2)
		self.assertEqual(result[0]['description'], 'Example statement.')
		self.assertEqual(result[0]['explanation'], 'Use the required algorithm.')
		cached_result = generate_revision_sheet_content([{
			'id': 1,
			'title': 'Example',
			'leetcode_id': 1,
			'difficulty': 'Easy',
			'description': '<p>Example statement.</p>',
		}])
		self.assertEqual(cached_result, result)
		request = urlopen_mock.call_args.args[0]
		self.assertEqual(request.full_url, 'http://localhost:11434/api/chat')
		request_body = json.loads(request.data)
		self.assertEqual(request_body['model'], 'qwen2.5-coder:1.5b')
		self.assertEqual(request_body['format'], 'json')
		self.assertEqual(request_body['options']['num_predict'], 1024)
		self.assertEqual(request_body['options']['num_thread'], 4)
		self.assertNotIn('Authorization', request.headers)
		urlopen_mock.assert_called_once()

	@patch('revise.integrations.urlopen')
	def test_generates_multiple_problems_in_separate_requests(self, urlopen_mock):
		from .integrations import generate_revision_sheet_content

		def response_for(problem_id):
			return BytesIO(json.dumps({
				'message': {
					'content': json.dumps({
						'problems': [{
							'problem_id': problem_id,
							'python_solution': 'def solve(): return True',
							'explanation': 'Return the computed result.',
							'test_cases': [
								{'input': '[]', 'expected_output': True},
								{'input': '[1]', 'expected_output': True},
							],
						}],
					}),
				},
			}).encode())

		urlopen_mock.side_effect = [response_for(1), response_for(2)]
		problems = [
			{
				'id': problem_id,
				'title': f'Problem {problem_id}',
				'leetcode_id': problem_id,
				'difficulty': 'Easy',
				'description': f'Description {problem_id}',
			}
			for problem_id in (1, 2)
		]

		result = generate_revision_sheet_content(problems)

		self.assertEqual([problem['problem_id'] for problem in result], [1, 2])
		self.assertEqual(result[0]['test_cases'][0]['expected_output'], 'true')
		self.assertEqual(urlopen_mock.call_count, 2)
		request_ids = [
			json.loads(json.loads(call.args[0].data)['messages'][1]['content'])['problem_id']
			for call in urlopen_mock.call_args_list
		]
		self.assertEqual(request_ids, [1, 2])

	@patch('revise.integrations.urlopen')
	def test_ollama_http_500_includes_server_error_detail(self, urlopen_mock):
		from .integrations import RevisionSheetGenerationError, generate_revision_sheet_content

		urlopen_mock.side_effect = HTTPError(
			'http://localhost:11434/api/chat',
			500,
			'Internal Server Error',
			{},
			BytesIO(b'{"error":"model requires more system memory than is available"}'),
		)

		with self.assertRaisesRegex(
			RevisionSheetGenerationError,
			'model requires more system memory',
		):
			generate_revision_sheet_content([{
				'id': 1,
				'title': 'Example',
				'leetcode_id': 1,
				'difficulty': 'Easy',
				'description': '<p>Example statement.</p>',
			}])

	@patch.dict('os.environ', {'OLLAMA_BASE_URL': 'not-a-url'})
	def test_invalid_ollama_url_returns_a_configuration_error(self):
		from .integrations import (
			RevisionSheetConfigurationError,
			generate_revision_sheet_content,
		)

		with self.assertRaises(RevisionSheetConfigurationError):
			generate_revision_sheet_content([])

	@patch('revise.integrations.urlopen', side_effect=URLError('connection refused'))
	def test_unavailable_ollama_returns_a_generation_error(self, urlopen_mock):
		from .integrations import RevisionSheetGenerationError, generate_revision_sheet_content

		with self.assertRaisesRegex(RevisionSheetGenerationError, 'Start Ollama'):
			generate_revision_sheet_content([{
				'id': 1,
				'title': 'Example',
				'leetcode_id': 1,
				'difficulty': 'Easy',
				'description': '<p>Example statement.</p>',
			}])
		urlopen_mock.assert_called_once()


class LeetCodeProblemImportTests(APITestCase):
	def setUp(self):
		self.user = get_user_model().objects.create_user(
			username='problem-import-user',
			password='secure-password-123',
		)
		self.client.force_authenticate(self.user)
		self.metadata = {
			'title': 'Two Sum',
			'slug': 'two-sum',
			'leetcode_id': 1,
			'difficulty': 'Easy',
			'description': '<p>Find two numbers.</p>',
			'pattern_names': ['Array', 'Hash Table'],
		}

	def test_parse_leetcode_url_accepts_optional_trailing_slash_and_query(self):
		self.assertEqual(
			parse_leetcode_url('https://leetcode.com/problems/two-sum?envType=study-plan'),
			'two-sum',
		)
		self.assertEqual(
			parse_leetcode_url('https://www.leetcode.com/problems/two-sum/'),
			'two-sum',
		)

	def test_parse_leetcode_url_rejects_non_problem_hosts_and_paths(self):
		for url in (
			'https://example.com/problems/two-sum/',
			'https://leetcode.com/discuss/two-sum/',
			'https://leetcode.com/problems/../',
			'javascript:alert(1)',
		):
			with self.subTest(url=url), self.assertRaises(ValueError):
				parse_leetcode_url(url)

	@patch('revise.integrations.fetch_problem_metadata')
	def test_preview_returns_metadata_without_creating_a_problem(self, fetch_metadata):
		fetch_metadata.return_value = self.metadata

		response = self.client.post(
			'/api/problems/preview-url/',
			{'url': 'https://leetcode.com/problems/two-sum/'},
			format='json',
		)

		self.assertEqual(response.status_code, 200)
		self.assertEqual(response.json()['pattern_names'], ['Array', 'Hash Table'])
		self.assertFalse(response.json()['is_tracked'])
		self.assertFalse(Problem.objects.filter(slug='two-sum').exists())
		fetch_metadata.assert_called_once_with('two-sum')

	def test_preview_rejects_invalid_url_without_contacting_leetcode(self):
		response = self.client.post(
			'/api/problems/preview-url/',
			{'url': 'https://example.com/problems/two-sum/'},
			format='json',
		)

		self.assertEqual(response.status_code, 400)
		self.assertIn('url', response.json())

	@patch('revise.integrations.fetch_problem_metadata')
	def test_add_creates_global_problem_and_user_progress(self, fetch_metadata):
		fetch_metadata.return_value = self.metadata

		response = self.client.post(
			'/api/problems/add-from-url/',
			{
				'url': 'https://leetcode.com/problems/two-sum/?source=import',
				'initial_confidence': 4,
			},
			format='json',
		)

		self.assertEqual(response.status_code, 201)
		problem = Problem.objects.get(slug='two-sum')
		progress = UserProblemProgress.objects.get(user=self.user, problem=problem)
		self.assertEqual(progress.source, 'manual')
		self.assertEqual(progress.confidence_rating, 4)
		self.assertEqual(set(problem.patterns.values_list('p_name', flat=True)), {'Array', 'Hash Table'})
		self.assertEqual(response.json()['problem']['leetcode_id'], 1)

	@patch('revise.integrations.fetch_problem_metadata')
	def test_repeated_add_is_idempotent_and_does_not_replace_review_state(self, fetch_metadata):
		problem = Problem.objects.create(
			title='Two Sum',
			leetcode_id=1,
			link='https://leetcode.com/problems/two-sum/',
			difficulty='Easy',
		)
		progress = UserProblemProgress.objects.create(
			user=self.user,
			problem=problem,
			is_tracked=True,
			confidence_rating=5,
			interval=12,
			repetition_number=3,
		)

		response = self.client.post(
			'/api/problems/add-from-url/',
			{'url': 'https://leetcode.com/problems/two-sum/', 'initial_confidence': 1},
			format='json',
		)

		self.assertEqual(response.status_code, 200)
		progress.refresh_from_db()
		self.assertEqual(progress.confidence_rating, 5)
		self.assertEqual(progress.interval, 12)
		fetch_metadata.assert_not_called()

	@patch('revise.integrations.fetch_problem_metadata')
	def test_add_reactivates_untracked_progress(self, fetch_metadata):
		problem = Problem.objects.create(
			title='Two Sum',
			leetcode_id=1,
			link='https://leetcode.com/problems/two-sum/',
			difficulty='Easy',
		)
		progress = UserProblemProgress.objects.create(
			user=self.user,
			problem=problem,
			is_tracked=False,
		)

		response = self.client.post(
			'/api/problems/add-from-url/',
			{'url': 'https://leetcode.com/problems/two-sum/'},
			format='json',
		)

		self.assertEqual(response.status_code, 200)
		progress.refresh_from_db()
		self.assertTrue(progress.is_tracked)
		fetch_metadata.assert_not_called()

	@patch('revise.integrations.fetch_problem_metadata')
	def test_metadata_network_failure_returns_gateway_error(self, fetch_metadata):
		fetch_metadata.side_effect = OSError('LeetCode unavailable')

		response = self.client.post(
			'/api/problems/add-from-url/',
			{'url': 'https://leetcode.com/problems/two-sum/'},
			format='json',
		)

		self.assertEqual(response.status_code, 502)
		self.assertFalse(Problem.objects.filter(slug='two-sum').exists())

	@patch('revise.integrations.fetch_problem_metadata_by_id')
	def test_add_by_id_fetches_metadata_and_tracks_problem(self, fetch_metadata):
		fetch_metadata.return_value = self.metadata

		response = self.client.post(
			'/api/problems/add-by-id/',
			{'leetcode_id': 1},
			format='json',
		)

		self.assertEqual(response.status_code, 201)
		self.assertEqual(response.json()['problem']['leetcode_id'], 1)
		progress = UserProblemProgress.objects.get(user=self.user)
		self.assertTrue(progress.is_tracked)
		self.assertEqual(progress.confidence_rating, 3)
		fetch_metadata.assert_called_once_with(1)

	@patch('revise.integrations.fetch_problem_metadata_by_id')
	def test_add_by_id_reuses_known_problem_without_fetching_metadata(self, fetch_metadata):
		problem = Problem.objects.create(
			title='Two Sum',
			leetcode_id=1,
			link='https://leetcode.com/problems/two-sum/',
			difficulty='Easy',
		)

		response = self.client.post(
			'/api/problems/add-by-id/',
			{'leetcode_id': '1'},
			format='json',
		)

		self.assertEqual(response.status_code, 201)
		self.assertEqual(response.json()['problem']['id'], problem.id)
		fetch_metadata.assert_not_called()

	def test_add_by_id_rejects_invalid_problem_numbers(self):
		for leetcode_id in ('abc', 0, -1):
			with self.subTest(leetcode_id=leetcode_id):
				response = self.client.post(
					'/api/problems/add-by-id/',
					{'leetcode_id': leetcode_id},
					format='json',
				)
				self.assertEqual(response.status_code, 400)

	def test_untrack_only_removes_the_authenticated_users_problem_from_the_list(self):
		problem = Problem.objects.create(
			title='Two Sum',
			leetcode_id=1,
			link='https://leetcode.com/problems/two-sum/',
			difficulty='Easy',
		)
		progress = UserProblemProgress.objects.create(user=self.user, problem=problem)

		response = self.client.delete(f'/api/problems/tracked/{progress.id}/')

		self.assertEqual(response.status_code, 204)
		progress.refresh_from_db()
		self.assertFalse(progress.is_tracked)

		other_user = get_user_model().objects.create_user(
			username='other-problem-user',
			password='secure-password-123',
		)
		other_progress = UserProblemProgress.objects.create(user=other_user, problem=problem)
		response = self.client.delete(f'/api/problems/tracked/{other_progress.id}/')
		self.assertEqual(response.status_code, 404)
		other_progress.refresh_from_db()
		self.assertTrue(other_progress.is_tracked)


class AuthenticationTests(APITestCase):
	def test_register_login_current_user_and_logout(self):
		register_response = self.client.post('/api/auth/register/', {
			'username': 'ada',
			'email': 'ada@example.com',
			'password': 'secure-password-123',
		}, format='json')

		self.assertEqual(register_response.status_code, 201)
		tokens = register_response.json()
		self.assertIn('access', tokens)
		self.assertIn('refresh', tokens)

		self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {tokens['access']}")
		me_response = self.client.get('/api/auth/me/')
		self.assertEqual(me_response.status_code, 200)
		self.assertEqual(me_response.json()['username'], 'ada')

		logout_response = self.client.post('/api/auth/logout/', {
			'refresh': tokens['refresh'],
		}, format='json')
		self.assertEqual(logout_response.status_code, 205)

		refresh_response = self.client.post('/api/token/refresh/', {
			'refresh': tokens['refresh'],
		}, format='json')
		self.assertEqual(refresh_response.status_code, 401)

	def test_login_rejects_invalid_credentials(self):
		get_user_model().objects.create_user(
			username='ada',
			password='secure-password-123',
		)

		response = self.client.post('/api/auth/login/', {
			'username': 'ada',
			'password': 'wrong-password',
		}, format='json')

		self.assertEqual(response.status_code, 401)

	def test_user_can_mark_problem_solved_and_view_profile(self):
		user = get_user_model().objects.create_user(username='ada', password='secure-password-123')
		pattern = Pattern.objects.create(p_name='Binary Search')
		problem = Problem.objects.create(
			title='Binary Search',
			leetcode_id=99999,
			link='https://leetcode.com/problems/binary-search/',
			difficulty='Easy',
			pattern=pattern,
		)
		refresh = RefreshToken.for_user(user)
		self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {refresh.access_token}')

		solve_response = self.client.post(f'/api/problems/{problem.id}/solve/', {'confidence': 4}, format='json')
		self.assertEqual(solve_response.status_code, 200)
		self.assertTrue(solve_response.json()['solved'])
		self.assertEqual(solve_response.json()['confidence'], 4)
		self.assertIsNotNone(solve_response.json()['next_revision'])
		self.assertEqual(UserProblem.objects.filter(user=user, problem=problem).count(), 1)

		profile_response = self.client.get('/api/auth/profile/')
		self.assertEqual(profile_response.status_code, 200)
		self.assertEqual(len(profile_response.json()['solved_problems']), 1)
		self.assertEqual(profile_response.json()['solved_problems'][0]['problem']['title'], 'Binary Search')

	def test_tracked_problems_returns_only_the_authenticated_users_tracked_items(self):
		user = get_user_model().objects.create_user(username='ada', password='secure-password-123')
		tracked = Problem.objects.create(
			title='Two Sum',
			leetcode_id=990001,
			link='https://leetcode.com/problems/two-sum/',
			difficulty='Easy',
		)
		untracked = Problem.objects.create(
			title='Binary Search',
			leetcode_id=990002,
			link='https://leetcode.com/problems/binary-search/',
			difficulty='Easy',
		)
		UserProblemProgress.objects.create(user=user, problem=tracked)
		UserProblemProgress.objects.create(user=user, problem=untracked, is_tracked=False)
		other_user = get_user_model().objects.create_user(username='grace', password='secure-password-123')
		UserProblemProgress.objects.create(user=other_user, problem=untracked)

		unauthenticated_response = self.client.get('/api/problems/tracked/')
		self.assertEqual(unauthenticated_response.status_code, 401)
		self.client.force_authenticate(user=user)

		response = self.client.get('/api/problems/tracked/')

		self.assertEqual(response.status_code, 200)
		self.assertEqual([item['problem']['id'] for item in response.json()], [tracked.id])

	def test_review_confidence_schedules_next_revision(self):
		user = get_user_model().objects.create_user(username='carl', password='secure-password-123')
		pattern = Pattern.objects.create(p_name='Dynamic Programming')
		problem = Problem.objects.create(
			title='Climbing Stairs',
			leetcode_id=70,
			link='https://leetcode.com/problems/climbing-stairs/',
			difficulty='Easy',
			pattern=pattern,
		)
		refresh = RefreshToken.for_user(user)
		self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {refresh.access_token}')

		response = self.client.post(f'/api/problems/{problem.id}/solve/', {'confidence': 1}, format='json')
		self.assertEqual(response.status_code, 200)
		self.assertEqual(response.json()['confidence'], 1)
		self.assertEqual(response.json()['revision_count'], 1)
		self.assertIsNotNone(response.json()['next_revision'])

		user_problem = UserProblem.objects.get(user=user, problem=problem)
		self.assertTrue(user_problem.solved)
		self.assertEqual(user_problem.confidence, 1)
		self.assertIsNotNone(user_problem.next_revision)
		self.assertEqual(ReviewEvent.objects.filter(user=user, problem=problem).count(), 1)

	def test_submit_review_adds_problem_to_solved_profile_and_dashboard(self):
		user = get_user_model().objects.create_user(username='mira', password='secure-password-123')
		problem = Problem.objects.create(
			title='Two Sum',
			leetcode_id=1,
			link='https://leetcode.com/problems/two-sum/',
			difficulty='Easy',
		)
		refresh = RefreshToken.for_user(user)
		self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {refresh.access_token}')

		response = self.client.post(
			'/api/revisions/submit-review/',
			{'problem_id': problem.id, 'confidence_rating': 4},
			format='json',
		)

		self.assertEqual(response.status_code, 200)
		self.assertTrue(UserProblem.objects.get(user=user, problem=problem).solved)
		self.client.post(
			'/api/revisions/submit-review/',
			{'problem_id': problem.id, 'confidence_rating': 5},
			format='json',
		)
		self.assertEqual(len(self.client.get('/api/auth/profile/').json()['solved_problems']), 1)
		self.assertEqual(self.client.get('/api/dashboard/').json()['problems_solved'], 1)
		self.assertEqual(ReviewEvent.objects.filter(user=user, problem=problem).count(), 2)

	def test_today_revisions_returns_due_items_for_logged_user(self):
		user = get_user_model().objects.create_user(username='dana', password='secure-password-123')
		other_user = get_user_model().objects.create_user(username='zoe', password='secure-password-123')
		pattern = Pattern.objects.create(p_name='Hash Map')
		problem = Problem.objects.create(
			title='Two Sum',
			leetcode_id=1,
			link='https://leetcode.com/problems/two-sum/',
			difficulty='Easy',
			pattern=pattern,
		)
		other_problem = Problem.objects.create(
			title='Group Anagrams',
			leetcode_id=49,
			link='https://leetcode.com/problems/group-anagrams/',
			difficulty='Medium',
			pattern=pattern,
		)
		UserProblem.objects.create(user=user, problem=problem, solved=True, next_revision=timezone.now() - timedelta(days=1), revision_count=1)
		UserProblem.objects.create(user=user, problem=other_problem, solved=True, next_revision=timezone.now() + timedelta(days=2), revision_count=1)
		UserProblem.objects.create(user=other_user, problem=problem, solved=True, next_revision=timezone.now() - timedelta(days=1), revision_count=1)

		refresh = RefreshToken.for_user(user)
		self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {refresh.access_token}')

		response = self.client.get('/api/revisions/today/')
		self.assertEqual(response.status_code, 200)
		self.assertEqual(len(response.json()), 1)
		self.assertEqual(response.json()[0]['problem']['title'], 'Two Sum')

	def test_weekly_assessment_returns_low_confidence_and_due_items_for_logged_user(self):
		user = get_user_model().objects.create_user(username='erin', password='secure-password-123')
		other_user = get_user_model().objects.create_user(username='frank', password='secure-password-123')
		pattern = Pattern.objects.create(p_name='Greedy')
		weak_problem = Problem.objects.create(
			title='Candy',
			leetcode_id=135,
			link='https://leetcode.com/problems/candy/',
			difficulty='Medium',
			pattern=pattern,
		)
		due_problem = Problem.objects.create(
			title='Jump Game',
			leetcode_id=55,
			link='https://leetcode.com/problems/jump-game/',
			difficulty='Hard',
			pattern=pattern,
		)
		other_problem = Problem.objects.create(
			title='Best Time to Buy and Sell Stock',
			leetcode_id=121,
			link='https://leetcode.com/problems/best-time-to-buy-and-sell-stock/',
			difficulty='Easy',
			pattern=pattern,
		)
		UserProblem.objects.create(user=user, problem=weak_problem, solved=True, confidence=1, next_revision=timezone.now() - timedelta(days=2), revision_count=3)
		UserProblem.objects.create(user=user, problem=due_problem, solved=True, confidence=3, next_revision=timezone.now() - timedelta(days=1), revision_count=2)
		UserProblem.objects.create(user=user, problem=other_problem, solved=True, confidence=5, next_revision=timezone.now() + timedelta(days=10), revision_count=4)
		UserProblem.objects.create(user=other_user, problem=weak_problem, solved=True, confidence=1, next_revision=timezone.now() - timedelta(days=2), revision_count=3)

		refresh = RefreshToken.for_user(user)
		self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {refresh.access_token}')

		response = self.client.get('/api/assessments/weekly/')
		self.assertEqual(response.status_code, 200)
		self.assertEqual(len(response.json()), 2)
		self.assertEqual([item['problem']['title'] for item in response.json()], ['Candy', 'Jump Game'])

	def test_dashboard_returns_personal_review_and_pattern_metrics(self):
		user = get_user_model().objects.create_user(username='grace', password='secure-password-123')
		other_user = get_user_model().objects.create_user(username='heidi', password='secure-password-123')
		strong_pattern = Pattern.objects.create(p_name='Sliding Window')
		weak_pattern = Pattern.objects.create(p_name='Dynamic Programming')
		strong_problem = Problem.objects.create(
			title='Longest Substring',
			leetcode_id=910003,
			link='https://leetcode.com/problems/longest-substring-without-repeating-characters/',
			difficulty='Medium',
			pattern=strong_pattern,
		)
		weak_problem = Problem.objects.create(
			title='Climbing Stairs',
			leetcode_id=910070,
			link='https://leetcode.com/problems/climbing-stairs/',
			difficulty='Easy',
			pattern=weak_pattern,
		)
		pending_problem = Problem.objects.create(
			title='House Robber',
			leetcode_id=910198,
			link='https://leetcode.com/problems/house-robber/',
			difficulty='Medium',
			pattern=weak_pattern,
		)
		now = timezone.now()
		yesterday = now - timedelta(days=1)
		UserProblem.objects.create(user=user, problem=strong_problem, solved=True, confidence=4, next_revision=now + timedelta(days=5), revision_count=2)
		UserProblem.objects.create(user=user, problem=weak_problem, solved=True, confidence=1, next_revision=now + timedelta(days=4), revision_count=2)
		UserProblem.objects.create(user=user, problem=pending_problem, solved=True, confidence=2, next_revision=now - timedelta(days=1), revision_count=1)
		UserProblem.objects.create(user=other_user, problem=strong_problem, solved=True, confidence=5, next_revision=now - timedelta(days=1), revision_count=1)
		ReviewEvent.objects.create(user=user, problem=strong_problem, confidence=5, scheduled_for=now - timedelta(days=3), reviewed_at=now)
		ReviewEvent.objects.create(user=user, problem=strong_problem, confidence=4, reviewed_at=yesterday)
		ReviewEvent.objects.create(user=user, problem=weak_problem, confidence=1, reviewed_at=now)
		ReviewEvent.objects.create(user=user, problem=weak_problem, confidence=2, reviewed_at=yesterday)
		ReviewEvent.objects.create(user=other_user, problem=strong_problem, confidence=1, reviewed_at=now)

		refresh = RefreshToken.for_user(user)
		self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {refresh.access_token}')
		response = self.client.get('/api/dashboard/')

		self.assertEqual(response.status_code, 200)
		self.assertEqual(response.json()['problems_solved'], 3)
		self.assertEqual(response.json()['problems_due_today'], 1)
		self.assertEqual(response.json()['revision_streak'], 2)
		self.assertEqual(response.json()['revision_completion_rate'], 50)
		self.assertEqual(response.json()['strongest_pattern']['name'], 'Sliding Window')
		self.assertEqual(response.json()['strongest_pattern']['average_confidence'], 4.5)
		self.assertEqual(response.json()['weakest_pattern']['name'], 'Dynamic Programming')
		self.assertEqual(response.json()['weakest_pattern']['average_confidence'], 1.67)

	def test_dashboard_requires_authentication(self):
		response = self.client.get('/api/dashboard/')
		self.assertEqual(response.status_code, 401)

	def test_dashboard_stats_returns_aggregated_metrics_and_grace_day_streaks(self):
		user = get_user_model().objects.create_user(username='stats-user')
		first_pattern = Pattern.objects.create(p_name='Arrays')
		second_pattern = Pattern.objects.create(p_name='Graphs')
		reviewed_problem = Problem.objects.create(
			title='Two Sum',
			leetcode_id=930001,
			link='https://leetcode.com/problems/two-sum/',
			difficulty='Easy',
			pattern=first_pattern,
		)
		pending_problem = Problem.objects.create(
			title='Number of Islands',
			leetcode_id=930002,
			link='https://leetcode.com/problems/number-of-islands/',
			difficulty='Medium',
			pattern=second_pattern,
		)
		now = timezone.now()
		today = timezone.localdate(now)
		UserProblemProgress.objects.create(
			user=user,
			problem=reviewed_problem,
			is_tracked=True,
			next_review_date=now + timedelta(days=10),
		)
		UserProblemProgress.objects.create(
			user=user,
			problem=pending_problem,
			is_tracked=True,
			next_review_date=now,
		)
		ReviewEvent.objects.create(
			user=user,
			problem=reviewed_problem,
			confidence=4,
			scheduled_for=now - timedelta(days=2),
			reviewed_at=now,
		)
		ReviewEvent.objects.create(
			user=user,
			problem=pending_problem,
			confidence=2,
			reviewed_at=now - timedelta(days=1),
		)
		ReviewEvent.objects.create(
			user=user,
			problem=reviewed_problem,
			confidence=3,
			reviewed_at=now - timedelta(days=3),
		)

		self.client.force_authenticate(user=user)
		response = self.client.get('/api/dashboard/stats/')
		payload = response.json()

		self.assertEqual(response.status_code, 200)
		self.assertEqual(payload['total_problems_tracked'], 2)
		self.assertEqual(payload['problems_due_today'], 1)
		self.assertEqual(payload['problems_due_this_week'], 1)
		self.assertEqual(payload['current_streak'], 3)
		self.assertEqual(payload['longest_streak'], 3)
		self.assertEqual(payload['revision_completion_7days'], 50)
		self.assertEqual(payload['total_reviews_done'], 3)
		self.assertEqual(payload['avg_confidence'], 3)
		self.assertEqual(payload['patterns_covered'], 2)
		self.assertEqual(payload['this_week_reviewed'], 3)
		self.assertEqual(payload['onboarding_status'], 'active')
		self.assertFalse(payload['has_leetcode_connected'])
		self.assertEqual(len(payload['activity_last_90days']), 90)
		self.assertEqual(payload['activity_last_90days'][-1]['date'], today.isoformat())

	def test_dashboard_stats_reports_empty_user_as_new_and_requires_authentication(self):
		response = self.client.get('/api/dashboard/stats/')
		self.assertEqual(response.status_code, 401)

		user = get_user_model().objects.create_user(username='new-stats-user')
		self.client.force_authenticate(user=user)
		response = self.client.get('/api/dashboard/stats/')

		self.assertEqual(response.status_code, 200)
		self.assertEqual(response.json()['onboarding_status'], 'new')
		self.assertEqual(response.json()['revision_completion_7days'], 0)
		self.assertIsNone(response.json()['avg_confidence'])
		self.assertEqual(response.json()['activity_last_90days'][-1]['count'], 0)

	def test_dashboard_uses_distinct_patterns_when_confidence_is_tied(self):
		user = get_user_model().objects.create_user(username='tie-user')
		pattern_names = ['Alpha Pattern', 'Zulu Pattern']
		for index, name in enumerate(pattern_names, start=1):
			pattern = Pattern.objects.create(p_name=name)
			problem = Problem.objects.create(
				title=f'Tied Pattern Problem {index}',
				leetcode_id=92000 + index,
				link=f'https://leetcode.com/problems/tied-pattern-{index}/',
				difficulty='Easy',
				pattern=pattern,
			)
			ReviewEvent.objects.create(user=user, problem=problem, confidence=4)

		self.client.force_authenticate(user=user)
		response = self.client.get('/api/dashboard/')

		self.assertEqual(response.status_code, 200)
		self.assertNotEqual(
			response.json()['strongest_pattern']['name'],
			response.json()['weakest_pattern']['name'],
		)


class AnalyticsTests(APITestCase):
	def setUp(self):
		self.user = get_user_model().objects.create_user(username='analytics-user')
		self.client.force_authenticate(user=self.user)
		self.pattern = Pattern.objects.create(p_name='Binary Search')
		self.unstarted_pattern = Pattern.objects.create(p_name='Graph Traversal')
		self.problem = Problem.objects.create(
			title='Search Insert Position',
			leetcode_id=35,
			link='https://leetcode.com/problems/search-insert-position/',
			difficulty='Easy',
			pattern=self.pattern,
		)
		self.second_problem = Problem.objects.create(
			title='Find First and Last Position',
			leetcode_id=34,
			link='https://leetcode.com/problems/find-first-and-last-position-of-element-in-sorted-array/',
			difficulty='Medium',
			pattern=self.pattern,
		)
		self.unstarted_problem = Problem.objects.create(
			title='Number of Islands',
			leetcode_id=200,
			link='https://leetcode.com/problems/number-of-islands/',
			difficulty='Medium',
			pattern=self.unstarted_pattern,
		)

	def test_analytics_endpoints_aggregate_user_data_and_recommend_actions(self):
		now = timezone.now()
		UserProblemProgress.objects.create(
			user=self.user,
			problem=self.problem,
			confidence_rating=2,
			next_review_date=now - timedelta(days=8),
		)
		UserProblemProgress.objects.create(
			user=self.user,
			problem=self.second_problem,
			confidence_rating=1,
			next_review_date=now + timedelta(days=2),
		)
		for days_ago, confidence in [(12, 5), (11, 4), (10, 4), (2, 2), (1, 1), (0, 1)]:
			ReviewEvent.objects.create(
				user=self.user,
				problem=self.problem,
				confidence=confidence,
				reviewed_at=now - timedelta(days=days_ago),
			)

		strength = self.client.get('/api/analytics/pattern-strength/')
		self.assertEqual(strength.status_code, 200)
		pattern_data = next(item for item in strength.json()['patterns'] if item['pattern_id'] == self.pattern.id)
		self.assertEqual(pattern_data['average_confidence'], 1.5)
		self.assertEqual(pattern_data['total_problems'], 2)
		self.assertEqual(pattern_data['trend'], 'declining')
		self.assertEqual(len(strength.json()['strongest']), 1)
		self.assertEqual(len(strength.json()['weakest']), 1)

		recommendations = self.client.get('/api/analytics/recommendations/')
		self.assertEqual(recommendations.status_code, 200)
		recommendation_types = {item['type'] for item in recommendations.json()}
		self.assertEqual(recommendation_types, {'weak_pattern', 'overdue', 'declining', 'not_started'})
		overdue_item = next(item for item in recommendations.json() if item['type'] == 'overdue')
		self.assertEqual(overdue_item['problem_ids'], [self.problem.id])
		not_started_item = next(
			item for item in recommendations.json()
			if item['type'] == 'not_started' and item['pattern_id'] == self.unstarted_pattern.id
		)
		self.assertEqual(not_started_item['problem_ids'], [self.unstarted_problem.id], recommendations.json())

		activity = self.client.get('/api/analytics/activity-heatmap/')
		self.assertEqual(activity.status_code, 200)
		self.assertEqual(len(activity.json()), 90)
		self.assertEqual(activity.json()[-1]['count'], 1)

		year_activity = self.client.get('/api/analytics/activity-heatmap/?days=365')
		self.assertEqual(year_activity.status_code, 200)
		self.assertEqual(len(year_activity.json()), 365)
		self.assertEqual(year_activity.json()[-1]['count'], 1)

		calendar_activity = self.client.get('/api/analytics/activity-heatmap/?days=year')
		self.assertEqual(calendar_activity.status_code, 200)
		calendar_start = timezone.localdate().replace(year=timezone.localdate().year - 1, day=1)
		self.assertEqual(calendar_activity.json()[0]['date'], calendar_start.isoformat())
		self.assertEqual(calendar_activity.json()[-1]['count'], 1)

		confidence = self.client.get('/api/analytics/confidence-trend/')
		self.assertEqual(confidence.status_code, 200)
		self.assertEqual(len(confidence.json()), 30)
		today = timezone.localdate()
		today_data = next(item for item in confidence.json() if item['date'] == today.isoformat())
		self.assertEqual(today_data['average_confidence'], 1)
		self.assertEqual(today_data['review_count'], 1)

	def test_analytics_endpoints_require_authentication(self):
		self.client.force_authenticate(user=None)
		for endpoint in (
			'/api/analytics/pattern-strength/',
			'/api/analytics/recommendations/',
			'/api/analytics/activity-heatmap/',
			'/api/analytics/confidence-trend/',
		):
			with self.subTest(endpoint=endpoint):
				self.assertEqual(self.client.get(endpoint).status_code, 401)


class SM2CalculatorTests(APITestCase):
	def test_first_review_uses_initial_interval(self):
		result = calculate_next_review(confidence=4, difficulty='Easy', ef=2.5, interval=0, rep_number=0)
		self.assertEqual(result['interval'], 1)
		self.assertEqual(result['repetition_number'], 1)
		self.assertGreaterEqual(result['easiness_factor'], 1.3)

	def test_failed_review_resets_repetition_and_interval(self):
		result = calculate_next_review(confidence=2, difficulty='Medium', ef=2.5, interval=6, rep_number=2)
		self.assertEqual(result['interval'], 1)
		self.assertEqual(result['repetition_number'], 0)
		self.assertGreaterEqual(result['easiness_factor'], 1.3)

	def test_many_consecutive_successes_grow_interval(self):
		result_1 = calculate_next_review(confidence=5, difficulty='Easy', ef=2.5, interval=0, rep_number=0)
		result_2 = calculate_next_review(confidence=5, difficulty='Easy', ef=result_1['easiness_factor'], interval=result_1['interval'], rep_number=result_1['repetition_number'])
		result_3 = calculate_next_review(confidence=5, difficulty='Easy', ef=result_2['easiness_factor'], interval=result_2['interval'], rep_number=result_2['repetition_number'])
		self.assertEqual(result_1['interval'], 1)
		self.assertGreater(result_2['interval'], result_1['interval'])
		self.assertGreater(result_3['interval'], result_2['interval'])
		self.assertEqual(result_3['repetition_number'], 3)

	def test_submit_review_updates_user_progress(self):
		user = get_user_model().objects.create_user(username='sm2-user', password='secure-password-123')
		problem = Problem.objects.create(
			title='Two Sum',
			leetcode_id=1,
			link='https://leetcode.com/problems/two-sum/',
			difficulty='Easy',
			pattern=Pattern.objects.create(p_name='Hash Map'),
		)
		self.client.force_authenticate(user=user)
		response = self.client.post('/api/revisions/submit-review/', {
			'problem_id': problem.id,
			'confidence_rating': 5,
		}, format='json')
		self.assertEqual(response.status_code, 200)
		self.assertIn('next_review_date', response.json())
		self.assertTrue(UserProblemProgress.objects.filter(user=user, problem=problem).exists())
		self.assertEqual(UserProblemProgress.objects.get(user=user, problem=problem).confidence_rating, 5)


class AssessmentTests(APITestCase):
	def setUp(self):
		self.user = get_user_model().objects.create_user(username='assessment-user')
		self.client.force_authenticate(user=self.user)
		self.pattern = Pattern.objects.create(p_name='Arrays')
		self.problems = [
			Problem.objects.create(
				title=f'Assessment Problem {index}',
				leetcode_id=91000 + index,
				link=f'https://leetcode.com/problems/assessment-{index}/',
				difficulty='Easy',
				pattern=self.pattern,
			)
			for index in range(5)
		]

	def test_pattern_assessment_includes_uncoded_sheet_questions_by_category(self):
		sheet_pattern = Pattern.objects.create(p_name='Sheet Category Pattern')
		sheet = DSASheet.objects.create(
			title='Saurabh sheet',
			owner=self.user,
			source_type=DSASheet.SourceType.USER_UPLOADED,
			visibility=DSASheet.Visibility.PRIVATE,
		)
		problems = [
			Problem.objects.create(
				title=f'Sheet Question {index}',
				leetcode_id=95000 + index,
				link=f'https://leetcode.com/problems/sheet-question-{index}/',
			)
			for index in range(5)
		]
		DSASheetProblem.objects.bulk_create([
			DSASheetProblem(sheet=sheet, problem=problem, order=index, category=sheet_pattern.p_name)
			for index, problem in enumerate(problems, start=1)
		])

		preview = self.client.post('/api/assessments/preview/', {
			'source_type': 'patterns',
			'pattern_ids': [sheet_pattern.id],
			'difficulty': 'Mixed',
		}, format='json')
		self.assertEqual(preview.status_code, 200)
		self.assertEqual(preview.json()['available'], 5)

		created = self.client.post('/api/assessments/create/', {
			'source_type': 'patterns',
			'pattern_ids': [sheet_pattern.id],
			'difficulty': 'Mixed',
			'question_count': 5,
			'duration_minutes': None,
			'randomize': False,
		}, format='json')
		self.assertEqual(created.status_code, 201)
		self.assertFalse(created.json()['problems'][0]['problem']['assessment_code_ready'])

		assessment_id = created.json()['id']
		self.client.post(f'/api/assessments/{assessment_id}/start/')
		for problem, answer in zip(problems[:3], ('solved', 'missed', 'attempted')):
			response = self.client.post(
				f'/api/assessments/{assessment_id}/submit-answer/',
				{'problem_id': problem.id, 'status': answer},
				format='json',
			)
			self.assertEqual(response.status_code, 200)

		result = self.client.post(f'/api/assessments/{assessment_id}/complete/').json()
		self.assertEqual(result['score_percentage'], 20)
		self.assertEqual(result['accepted_count'], 1)
		self.assertEqual(result['incorrect_count'], 1)
		self.assertEqual(result['unattempted_count'], 2)
		self.assertEqual(result['accuracy_percentage'], 33)
		self.assertEqual(result['pattern_breakdown'][0]['name'], sheet_pattern.p_name)
		self.assertEqual(result['difficulty_breakdown'][0]['difficulty'], 'Unspecified')

	def test_custom_assessment_preview_create_visit_and_completion_metrics(self):
		for index, problem in enumerate(self.problems):
			problem.starter_code = 'def solve():\n    return 1\n'
			problem.execution_config = {'mode': 'function', 'function_name': 'solve'}
			problem.save(update_fields=['starter_code', 'execution_config'])
			ProblemTestCase.objects.create(
				problem=problem,
				input_data={},
				expected_output=1,
				case_type=ProblemTestCase.CaseType.SAMPLE,
				order=1,
				name=f'Sample {index}',
			)

		preview = self.client.post('/api/assessments/preview/', {
			'pattern_ids': [self.pattern.id],
			'difficulty': 'Easy',
			'include_solved': False,
			'avoid_attempted': True,
		}, format='json')
		self.assertEqual(preview.status_code, 200)
		self.assertEqual(preview.json()['available'], 5)

		created = self.client.post('/api/assessments/create/', {
			'pattern_ids': [self.pattern.id],
			'difficulty': 'Easy',
			'question_count': 5,
			'duration_minutes': 30,
			'randomize': False,
		}, format='json')
		self.assertEqual(created.status_code, 201)
		assessment_id = created.json()['id']

		started = self.client.post(f'/api/assessments/{assessment_id}/start/', format='json')
		self.assertEqual(started.status_code, 200)
		self.assertIsNotNone(started.json()['deadline'])

		visited = self.client.post(
			f'/api/assessments/{assessment_id}/visit/',
			{'problem_id': self.problems[0].id, 'seconds': 37},
			format='json',
		)
		self.assertEqual(visited.status_code, 200)
		self.assertEqual(visited.json()['time_spent_seconds'], 37)

		result = self.client.post(f'/api/assessments/{assessment_id}/complete/', format='json')
		self.assertEqual(result.status_code, 200)
		data = result.json()
		self.assertEqual(data['status'], 'completed')
		self.assertEqual(data['unattempted_count'], 5)
		self.assertEqual(data['accepted_count'], 0)
		self.assertEqual(data['difficulty_breakdown'][0]['difficulty'], 'Easy')

	def test_sheet_source_assessment_snapshots_selected_questions(self):
		for index, problem in enumerate(self.problems):
			problem.starter_code = 'def solve():\n    return 1\n'
			problem.execution_config = {'mode': 'function', 'function_name': 'solve'}
			problem.save(update_fields=['starter_code', 'execution_config'])
			ProblemTestCase.objects.create(
				problem=problem,
				input_data={},
				expected_output=1,
				case_type=ProblemTestCase.CaseType.SAMPLE,
				order=1,
				name=f'Sheet sample {index}',
			)
		sheet = DSASheet.objects.create(
			title='Assessment source sheet',
			owner=self.user,
			source_type=DSASheet.SourceType.USER_UPLOADED,
			visibility=DSASheet.Visibility.PRIVATE,
		)
		DSASheetProblem.objects.bulk_create([
			DSASheetProblem(sheet=sheet, problem=problem, order=index)
			for index, problem in enumerate(self.problems, start=1)
		])

		preview = self.client.post('/api/assessments/preview/', {
			'source_type': 'sheet',
			'sheet_slug': sheet.slug,
			'selected_problem_ids': [problem.id for problem in self.problems],
			'difficulty': 'Mixed',
		}, format='json')
		self.assertEqual(preview.status_code, 200)
		self.assertEqual(preview.json()['available'], 5)

		created = self.client.post('/api/assessments/create/', {
			'source_type': 'sheet',
			'sheet_slug': sheet.slug,
			'selected_problem_ids': [problem.id for problem in self.problems],
			'question_count': 5,
			'duration_minutes': None,
			'randomize': False,
		}, format='json')
		self.assertEqual(created.status_code, 201)
		assessment = Assessment.objects.get(pk=created.json()['id'])
		self.assertEqual(assessment.source_sheet, sheet)
		self.assertEqual(
			list(assessment.problems.values_list('problem_id', flat=True)),
			[problem.id for problem in self.problems],
		)

		sheet.delete()
		assessment.refresh_from_db()
		self.assertIsNone(assessment.source_sheet)
		self.assertEqual(assessment.problems.count(), 5)

	def test_custom_source_only_includes_selected_executable_problems(self):
		for index, problem in enumerate(self.problems):
			problem.starter_code = 'def solve():\n    return 1\n'
			problem.execution_config = {'mode': 'function', 'function_name': 'solve'}
			problem.save(update_fields=['starter_code', 'execution_config'])
			ProblemTestCase.objects.create(
				problem=problem,
				input_data={},
				expected_output=1,
				case_type=ProblemTestCase.CaseType.SAMPLE,
				order=1,
				name=f'Custom sample {index}',
			)
		extra_problem = Problem.objects.create(
			title='Not selected custom source problem',
			leetcode_id=91999,
			link='https://leetcode.com/problems/not-selected-custom-source-problem/',
			difficulty='Easy',
			starter_code='def solve():\n    return 1\n',
			execution_config={'mode': 'function', 'function_name': 'solve'},
		)
		ProblemTestCase.objects.create(
			problem=extra_problem,
			input_data={},
			expected_output=1,
			case_type=ProblemTestCase.CaseType.SAMPLE,
			order=1,
		)
		response = self.client.post('/api/assessments/preview/', {
			'source_type': 'custom',
			'selected_problem_ids': [problem.id for problem in self.problems],
			'difficulty': 'Easy',
		}, format='json')

		self.assertEqual(response.status_code, 200)
		self.assertEqual(response.json()['available'], 5)

	def test_generation_prioritizes_very_overdue_before_weak_and_recent(self):
		now = timezone.now()
		for problem in self.problems:
			UserProblemProgress.objects.create(
				user=self.user,
				problem=problem,
				next_review_date=now + timedelta(days=2),
			)
		UserProblemProgress.objects.filter(
			user=self.user,
			problem=self.problems[0],
		).update(next_review_date=now - timedelta(days=4))
		UserProblemProgress.objects.filter(
			user=self.user,
			problem=self.problems[1],
		).update(confidence_rating=2)
		ReviewEvent.objects.create(user=self.user, problem=self.problems[1], confidence=2)
		UserProblemProgress.objects.filter(
			user=self.user,
			problem=self.problems[2],
		).update(last_reviewed_at=now - timedelta(hours=1))

		assessment = generate_weekly_assessment(self.user)
		selected_ids = list(assessment.problems.values_list('problem_id', flat=True))

		self.assertEqual(assessment.total_problems, 5)
		self.assertEqual(selected_ids[0], self.problems[0].id)
		self.assertEqual(selected_ids[1], self.problems[1].id)
		self.assertEqual(selected_ids[2], self.problems[2].id)
		self.assertEqual(generate_weekly_assessment(self.user).id, assessment.id)

	def test_assessment_lifecycle_scores_answers_and_feeds_sm2_once(self):
		assessment = Assessment.objects.create(
			user=self.user,
			time_limit_minutes=20,
			total_problems=2,
		)
		AssessmentProblem.objects.create(
			assessment=assessment,
			problem=self.problems[0],
		)
		AssessmentProblem.objects.create(
			assessment=assessment,
			problem=self.problems[1],
		)

		start_response = self.client.post(f'/api/assessments/{assessment.id}/start/')
		self.assertEqual(start_response.status_code, 200)
		self.assertEqual(start_response.json()['status'], 'in_progress')

		answer_response = self.client.post(
			f'/api/assessments/{assessment.id}/submit-answer/',
			{'problem_id': self.problems[0].id, 'status': 'solved'},
			format='json',
		)
		self.assertEqual(answer_response.status_code, 200)
		self.assertEqual(answer_response.json()['status'], 'solved')

		result = self.client.post(f'/api/assessments/{assessment.id}/complete/').json()
		self.assertEqual(result['status'], 'completed')
		self.assertEqual(result['score_percentage'], 50)
		self.assertEqual(result['problems'][1]['status'], 'missed')
		self.assertEqual(
			UserProblemProgress.objects.get(user=self.user, problem=self.problems[0]).confidence_rating,
			4,
		)
		self.assertEqual(
			UserProblemProgress.objects.get(user=self.user, problem=self.problems[1]).confidence_rating,
			1,
		)
		self.assertEqual(ReviewEvent.objects.filter(user=self.user).count(), 2)
		self.client.post(f'/api/assessments/{assessment.id}/complete/')
		self.assertEqual(ReviewEvent.objects.filter(user=self.user).count(), 2)

	def test_current_and_history_are_user_scoped(self):
		for problem in self.problems:
			UserProblemProgress.objects.create(user=self.user, problem=problem)
		current_response = self.client.get('/api/assessments/current/')
		self.assertEqual(current_response.status_code, 200)
		self.assertEqual(current_response.json()['total_problems'], 5)
		self.assertEqual(len(self.client.get('/api/assessments/history/').json()), 1)

		other_user = get_user_model().objects.create_user(username='another-assessment-user')
		self.client.force_authenticate(user=other_user)
		self.assertEqual(self.client.get('/api/assessments/history/').json(), [])

	def test_generate_assessments_command_is_repeatable(self):
		for problem in self.problems:
			UserProblemProgress.objects.create(user=self.user, problem=problem)
		call_command('generate_assessments', stdout=StringIO())
		call_command('generate_assessments', stdout=StringIO())
		self.assertEqual(Assessment.objects.filter(user=self.user).count(), 1)

	def test_fifteenth_tracked_problem_creates_five_question_pattern_diverse_assessment(self):
		patterns = [
			Pattern.objects.create(p_name=f'Milestone Pattern {index}')
			for index in range(5)
		]
		all_problems = []
		for pattern_index, pattern in enumerate(patterns):
			for version, confidence in enumerate((1, 4, 5)):
				problem = Problem.objects.create(
					title=f'Milestone {pattern_index}-{version}',
					leetcode_id=92000 + pattern_index * 3 + version,
					link=f'https://leetcode.com/problems/milestone-{pattern_index}-{version}/',
					difficulty='Medium',
					pattern=pattern,
				)
				all_problems.append((problem, confidence))

		for problem, confidence in all_problems[:-1]:
			UserProblemProgress.objects.create(
				user=self.user,
				problem=problem,
				confidence_rating=confidence,
			)

		self.assertEqual(generate_milestone_assessments(self.user), [])
		last_problem, _ = all_problems[-1]
		response = self.client.post(
			'/api/problems/add-by-id/',
			{'leetcode_id': last_problem.leetcode_id},
			format='json',
		)
		self.assertEqual(response.status_code, 201)

		assessment = Assessment.objects.get(user=self.user, trigger_problem_count=15)
		self.assertEqual(assessment.total_problems, 5)
		selected = list(assessment.problems.select_related('problem__pattern').order_by('id'))
		self.assertEqual(
			{entry.problem.pattern_id for entry in selected},
			{pattern.id for pattern in patterns},
		)
		self.assertEqual(
			{entry.problem_id for entry in selected},
			{problem.id for problem, _ in all_problems[::3]},
		)
		current_response = self.client.get('/api/assessments/current/')
		self.assertEqual(current_response.json()['id'], assessment.id)
		self.assertEqual(current_response.json()['trigger_problem_count'], 15)

	def test_each_fifteen_problem_milestone_is_created_once(self):
		patterns = [
			Pattern.objects.create(p_name=f'Milestone Repeat Pattern {index}')
			for index in range(5)
		]
		for index in range(30):
			problem = Problem.objects.create(
				title=f'Milestone Repeat {index}',
				leetcode_id=93000 + index,
				link=f'https://leetcode.com/problems/milestone-repeat-{index}/',
				difficulty='Easy',
				pattern=patterns[index % len(patterns)],
			)
			UserProblemProgress.objects.create(user=self.user, problem=problem)

		generated = generate_milestone_assessments(self.user)
		self.assertEqual({assessment.trigger_problem_count for assessment in generated}, {15, 30})
		selected_for_15 = set(
			AssessmentProblem.objects.filter(
				assessment__user=self.user,
				assessment__trigger_problem_count=15,
			).values_list('problem_id', flat=True)
		)
		selected_for_30 = set(
			AssessmentProblem.objects.filter(
				assessment__user=self.user,
				assessment__trigger_problem_count=30,
			).values_list('problem_id', flat=True)
		)
		self.assertTrue(selected_for_15.isdisjoint(selected_for_30))
		generate_milestone_assessments(self.user)
		self.assertEqual(
			Assessment.objects.filter(user=self.user, trigger_problem_count__isnull=False).count(),
			2,
		)


class CuratedSheetTests(APITestCase):
	def setUp(self):
		self.user = get_user_model().objects.create_user(username='sheet-user', password='secure-password-123')
		self.client.force_authenticate(user=self.user)
		self.sheet = DSASheet.objects.create(
			title='Blind 75',
			slug='blind-75-test',
			description='A focused list',
			is_featured=True,
		)
		self.first_problem = Problem.objects.create(
			title='Two Sum',
			leetcode_id=801,
			link='https://leetcode.com/problems/two-sum/',
			difficulty='Easy',
			pattern=Pattern.objects.create(p_name='Hash Map'),
		)
		self.second_problem = Problem.objects.create(
			title='Maximum Subarray',
			leetcode_id=802,
			link='https://leetcode.com/problems/maximum-subarray/',
			difficulty='Medium',
			pattern=Pattern.objects.create(p_name='Dynamic Programming'),
		)
		DSASheetProblem.objects.create(
			sheet=self.sheet,
			problem=self.first_problem,
			order=1,
			category='Arrays & Hashing',
		)
		DSASheetProblem.objects.create(
			sheet=self.sheet,
			problem=self.second_problem,
			order=2,
			category='Dynamic Programming',
		)

	def test_sheet_list_and_detail_include_per_user_progress(self):
		empty_sheet = DSASheet.objects.create(title='Empty sheet', slug='empty-sheet')
		list_response = self.client.get('/api/sheets/')
		self.assertEqual(list_response.status_code, 200)
		self.assertNotIn(empty_sheet.slug, [sheet['slug'] for sheet in list_response.json()])
		sheet_summary = next(sheet for sheet in list_response.json() if sheet['slug'] == 'blind-75-test')
		self.assertEqual(sheet_summary['title'], 'Blind 75')
		self.assertEqual(sheet_summary['progress'], {'tracked': 0, 'total': 2})

		detail_response = self.client.get('/api/sheets/blind-75-test/')
		self.assertEqual(detail_response.status_code, 200)
		self.assertEqual(len(detail_response.json()['categories']), 2)
		problem = detail_response.json()['categories'][0]['problems'][0]
		self.assertFalse(problem['is_tracked_by_user'])
		self.assertEqual(problem['order'], 1)
		self.assertEqual(self.client.get('/api/sheets/empty-sheet/').status_code, 404)

	def test_progress_annotations_are_scoped_to_the_authenticated_user(self):
		other_user = get_user_model().objects.create_user(username='other-sheet-user')
		UserProblemProgress.objects.create(user=self.user, problem=self.first_problem)
		UserProblemProgress.objects.create(user=other_user, problem=self.second_problem)

		sheet_summary = next(
			sheet for sheet in self.client.get('/api/sheets/').json()
			if sheet['slug'] == self.sheet.slug
		)
		self.assertEqual(sheet_summary['tracked_count'], 1)
		self.assertEqual(sheet_summary['progress'], {'tracked': 1, 'total': 2})

		detail = self.client.get(f'/api/sheets/{self.sheet.slug}/').json()
		tracked_status = {
			item['problem']['id']: item['is_tracked_by_user']
			for category in detail['categories']
			for item in category['problems']
		}
		self.assertTrue(tracked_status[self.first_problem.id])
		self.assertFalse(tracked_status[self.second_problem.id])

	def test_track_all_adds_sm2_progress_once(self):
		first_response = self.client.post('/api/sheets/blind-75-test/track-all/', {}, format='json')
		second_response = self.client.post('/api/sheets/blind-75-test/track-all/', {}, format='json')

		self.assertEqual(first_response.status_code, 200)
		self.assertEqual(first_response.json()['added_count'], 2)
		self.assertEqual(second_response.json()['added_count'], 0)
		self.assertEqual(UserProblemProgress.objects.filter(user=self.user, is_tracked=True).count(), 2)

	def test_track_selected_rejects_ids_not_in_sheet(self):
		response = self.client.post(
			'/api/sheets/blind-75-test/track-selected/',
			{'problem_ids': [self.first_problem.id, 999999]},
			format='json',
		)

		self.assertEqual(response.status_code, 400)
		self.assertFalse(UserProblemProgress.objects.filter(user=self.user).exists())

	def test_track_selected_adds_only_requested_problem(self):
		response = self.client.post(
			'/api/sheets/blind-75-test/track-selected/',
			{'problem_ids': [self.second_problem.id]},
			format='json',
		)

		self.assertEqual(response.status_code, 200)
		self.assertEqual(response.json()['added_count'], 1)
		self.assertTrue(UserProblemProgress.objects.filter(user=self.user, problem=self.second_problem, is_tracked=True).exists())
		detail = self.client.get('/api/sheets/blind-75-test/').json()
		tracked_problem = next(
			problem
			for category in detail['categories']
			for problem in category['problems']
			if problem['problem']['id'] == self.second_problem.id
		)
		self.assertTrue(tracked_problem['is_tracked_by_user'])

	def test_track_selected_reactivates_previously_untracked_progress(self):
		UserProblemProgress.objects.create(
			user=self.user,
			problem=self.first_problem,
			is_tracked=False,
		)

		response = self.client.post(
			'/api/sheets/blind-75-test/track-selected/',
			{'problem_ids': [self.first_problem.id]},
			format='json',
		)

		self.assertEqual(response.status_code, 200)
		self.assertEqual(response.json()['added_count'], 1)
		self.assertTrue(UserProblemProgress.objects.get(user=self.user, problem=self.first_problem).is_tracked)

	def test_seed_command_is_repeatable_with_local_sample_json(self):
		fixture = Path(__file__).resolve().parent / 'data' / 'sheets' / 'blind-75.json'
		call_command('seed_sheets', path=fixture, stdout=StringIO())
		call_command('seed_sheets', path=fixture, stdout=StringIO())

		sheet = DSASheet.objects.get(slug='blind-75')
		self.assertEqual(sheet.problems.count(), 5)
		self.assertEqual(sheet.total_problems, 5)
		self.assertTrue(sheet.is_featured)


class UserSheetImportTests(APITestCase):
	def setUp(self):
		self.user = get_user_model().objects.create_user(username='user-sheet-import')
		self.client.force_authenticate(self.user)

	def test_private_user_sheet_is_not_visible_to_other_users(self):
		created = self.client.post('/api/sheets/create/', {
			'title': 'Private practice',
			'description': 'Only for this owner.',
		}, format='json')
		self.assertEqual(created.status_code, 201)
		slug = created.json()['slug']

		other_user = get_user_model().objects.create_user(username='other-private-sheet-user')
		self.client.force_authenticate(other_user)
		self.assertNotIn(slug, [sheet['slug'] for sheet in self.client.get('/api/sheets/').json()])
		self.assertEqual(self.client.get(f'/api/sheets/{slug}/').status_code, 404)
		self.assertEqual(
			self.client.patch(f'/api/sheets/{slug}/edit/', {'title': 'Changed'}, format='json').status_code,
			404,
		)

	def test_csv_preview_and_confirm_create_a_private_user_sheet(self):
		upload = SimpleUploadedFile(
			'practice.csv',
			b'title,leetcode_id,url,difficulty,pattern,description\nImported Problem,123456,https://leetcode.com/problems/imported-problem/,Easy,Two Pointers,"<p>Find the required pair.</p>"\n',
			content_type='text/csv',
		)
		preview = self.client.post('/api/sheets/import/preview/', {'file': upload}, format='multipart')

		self.assertEqual(preview.status_code, 200)
		payload = preview.json()
		self.assertEqual(payload['rows'][0]['status'], 'new')
		self.assertTrue(payload['rows'][0]['selected'])

		created = self.client.post('/api/sheets/import/confirm/', {
			'title': 'Imported practice list',
			'description': 'A CSV import',
			'visibility': 'private',
			'rows': payload['rows'],
		}, format='json')

		self.assertEqual(created.status_code, 201)
		sheet = DSASheet.objects.get(slug=created.json()['sheet']['slug'])
		self.assertEqual(sheet.owner, self.user)
		self.assertEqual(sheet.source_type, DSASheet.SourceType.USER_UPLOADED)
		self.assertEqual(sheet.visibility, DSASheet.Visibility.PRIVATE)
		self.assertEqual(sheet.problems.get().category, 'Two Pointers')
		self.assertEqual(sheet.problems.get().problem.description, '<p>Find the required pair.</p>')
		self.assertEqual(
			list(sheet.problems.get().problem.patterns.values_list('p_name', flat=True)),
			['Two Pointers'],
		)

	def test_csv_import_uses_sheet_category_as_pattern_when_pattern_is_missing(self):
		upload = SimpleUploadedFile(
			'categorized.csv',
			b'title,leetcode_id,url,difficulty,category\nCategorized Problem,123457,https://leetcode.com/problems/categorized-problem/,Easy,Sliding Window\n',
			content_type='text/csv',
		)
		preview = self.client.post('/api/sheets/import/preview/', {'file': upload}, format='multipart')
		created = self.client.post('/api/sheets/import/confirm/', {
			'title': 'Categorized practice',
			'rows': preview.json()['rows'],
		}, format='json')

		self.assertEqual(created.status_code, 201)
		problem = DSASheet.objects.get(slug=created.json()['sheet']['slug']).problems.get().problem
		self.assertEqual(list(problem.patterns.values_list('p_name', flat=True)), ['Sliding Window'])

	def test_csv_preview_accepts_630_rows(self):
		rows = ['title,leetcode_id,url,difficulty']
		rows.extend(
			f'Imported Problem {index},{300000 + index},https://leetcode.com/problems/imported-problem-{index}/,Easy'
			for index in range(630)
		)
		upload = SimpleUploadedFile(
			'large-practice.csv',
			('\n'.join(rows) + '\n').encode('utf-8'),
			content_type='text/csv',
		)

		response = self.client.post('/api/sheets/import/preview/', {'file': upload}, format='multipart')

		self.assertEqual(response.status_code, 200)
		self.assertEqual(len(response.json()['rows']), 630)

	def test_csv_preview_normalizes_common_export_values_instead_of_marking_them_invalid(self):
		upload = SimpleUploadedFile(
			'export.csv',
			b'Problem #,Problem Name,Problem Link,Level\n1.0,11 | Two Sum,[Two Sum](https://leetcode.com/problems/two-sum/description/),M\n',
			content_type='text/csv',
		)

		response = self.client.post('/api/sheets/import/preview/', {'file': upload}, format='multipart')

		self.assertEqual(response.status_code, 200)
		row = response.json()['rows'][0]
		self.assertEqual(row['status'], 'new')
		self.assertTrue(row['selected'])
		self.assertEqual(row['title'], 'Two Sum')
		self.assertEqual(row['leetcode_id'], '1')
		self.assertEqual(row['url'], 'https://leetcode.com/problems/two-sum/')
		self.assertEqual(row['difficulty'], 'Medium')

	def test_source_csv_fields_import_new_problems_without_inventing_difficulty(self):
		upload = SimpleUploadedFile(
			'source-format.csv',
			b'Pattern,Problem Name,LeetCode ID,LeetCode Link\n'
			b'DYNAMIC PROGRAMMING,4Sum II,454,https://leetcode.com/problemset/?search=454\n',
			content_type='text/csv',
		)

		preview = self.client.post('/api/sheets/import/preview/', {'file': upload}, format='multipart')

		self.assertEqual(preview.status_code, 200)
		row = preview.json()['rows'][0]
		self.assertEqual(row['title'], '4Sum II')
		self.assertEqual(row['leetcode_id'], '454')
		self.assertEqual(row['url'], 'https://leetcode.com/problemset/?search=454')
		self.assertEqual(row['patterns'], ['DYNAMIC PROGRAMMING'])
		self.assertEqual(row['difficulty'], '')
		self.assertEqual(row['status'], 'new')
		self.assertTrue(row['selected'])

		created = self.client.post('/api/sheets/import/confirm/', {
			'title': 'Imported source format',
			'rows': [row],
		}, format='json')

		self.assertEqual(created.status_code, 201)
		problem = Problem.objects.get(leetcode_id=454)
		self.assertEqual(problem.link, 'https://leetcode.com/problemset/?search=454')
		self.assertEqual(problem.difficulty, '')
		self.assertEqual(list(problem.patterns.values_list('p_name', flat=True)), ['Dynamic Programming'])
		self.assertEqual(created.json()['summary']['source_rows_imported'], 1)

	def test_repeated_source_ids_merge_patterns_without_changing_user_history(self):
		existing_pattern = Pattern.objects.create(p_name='Existing Association')
		problem = Problem.objects.create(
			title='Two Sum',
			leetcode_id=1,
			link='https://leetcode.com/problems/two-sum/',
			difficulty='Easy',
		)
		problem.patterns.add(existing_pattern)
		now = timezone.now()
		progress = UserProblemProgress.objects.create(
			user=self.user,
			problem=problem,
			easiness_factor=2.2,
			interval=14,
			repetition_number=5,
			confidence_rating=4,
			last_reviewed_at=now,
			next_review_date=now + timedelta(days=14),
		)
		review = ReviewEvent.objects.create(user=self.user, problem=problem, confidence=4, reviewed_at=now)
		original_progress = (
			progress.easiness_factor,
			progress.interval,
			progress.repetition_number,
			progress.confidence_rating,
			progress.last_reviewed_at,
			progress.next_review_date,
		)
		upload = SimpleUploadedFile(
			'repeated-patterns.csv',
			b'Pattern,Problem Name,LeetCode ID,LeetCode Link\n'
			b'ARRAYS & HASHING,Two Sum,1,https://leetcode.com/problemset/?search=1\n'
			b'TWO POINTERS,Two Sum variant,1,https://leetcode.com/problemset/?search=1\n',
			content_type='text/csv',
		)

		preview = self.client.post('/api/sheets/import/preview/', {'file': upload}, format='multipart')

		self.assertEqual(preview.status_code, 200)
		rows = preview.json()['rows']
		self.assertEqual(len(rows), 2)
		self.assertTrue(all(row['selected'] for row in rows))
		self.assertEqual(rows[1]['status'], 'same_problem')

		created = self.client.post('/api/sheets/import/confirm/', {
			'title': 'Repeated source rows',
			'rows': rows,
		}, format='json')

		self.assertEqual(created.status_code, 201)
		self.assertEqual(created.json()['summary']['source_rows_imported'], 2)
		self.assertEqual(created.json()['summary']['imported_rows'], 1)
		self.assertEqual(created.json()['summary']['merged_pattern_rows'], 1)
		self.assertEqual(DSASheetProblem.objects.get(sheet__slug=created.json()['sheet']['slug']).problem, problem)
		self.assertEqual(
			set(problem.patterns.values_list('p_name', flat=True)),
			{'Existing Association', 'ARRAYS & HASHING', 'Two Pointers'},
		)
		progress.refresh_from_db()
		self.assertEqual((
			progress.easiness_factor,
			progress.interval,
			progress.repetition_number,
			progress.confidence_rating,
			progress.last_reviewed_at,
			progress.next_review_date,
		), original_progress)
		self.assertTrue(ReviewEvent.objects.filter(pk=review.pk).exists())

	def test_csv_preview_completes_metadata_from_an_exact_catalog_title(self):
		existing = Problem.objects.create(
			title='Catalog Match from Title',
			leetcode_id=123460,
			link='https://leetcode.com/problems/catalog-match-from-title/',
			difficulty='Medium',
		)
		upload = SimpleUploadedFile(
			'problems.csv',
			b'Question Name,Level\nCatalog Match from Title,Medium\n',
			content_type='text/csv',
		)

		preview = self.client.post('/api/sheets/import/preview/', {'file': upload}, format='multipart')

		self.assertEqual(preview.status_code, 200)
		row = preview.json()['rows'][0]
		self.assertTrue(row['selected'])
		self.assertEqual(row['leetcode_id'], str(existing.leetcode_id))
		self.assertEqual(row['url'], existing.link)

		created = self.client.post('/api/sheets/import/confirm/', {
			'title': 'Imported by title match',
			'rows': [row],
		}, format='json')
		self.assertEqual(created.status_code, 201)
		self.assertEqual(
			DSASheet.objects.get(slug=created.json()['sheet']['slug']).problems.get().problem,
			existing,
		)

	def test_invalid_selected_import_row_does_not_create_partial_data(self):
		rows = [
			{
				'title': 'Valid first problem',
				'leetcode_id': '123457',
				'url': 'https://leetcode.com/problems/valid-first-problem/',
				'difficulty': 'Easy',
				'selected': True,
				'patterns': [],
			},
			{
				'title': 'Invalid second problem',
				'leetcode_id': '123458',
				'url': 'https://example.com/not-a-problem/',
				'difficulty': 'Medium',
				'selected': True,
				'patterns': [],
			},
		]

		response = self.client.post('/api/sheets/import/confirm/', {
			'title': 'Invalid batch',
			'rows': rows,
		}, format='json')

		self.assertEqual(response.status_code, 400)
		self.assertFalse(DSASheet.objects.filter(title='Invalid batch').exists())
		self.assertFalse(Problem.objects.filter(leetcode_id__in=[123457, 123458]).exists())

	def test_matching_leetcode_id_reuses_problem_without_overwriting_catalog_metadata(self):
		existing = Problem.objects.create(
			title='Catalog Problem',
			leetcode_id=123459,
			link='https://leetcode.com/problems/catalog-problem/',
			difficulty='Easy',
		)
		row = {
			'title': 'Different imported title',
			'leetcode_id': str(existing.leetcode_id),
			'url': existing.link,
			'difficulty': 'Easy',
			'selected': True,
			'patterns': [],
		}
		response = self.client.post('/api/sheets/import/confirm/', {
			'title': 'Matched by ID',
			'rows': [row],
		}, format='json')

		self.assertEqual(response.status_code, 201)
		self.assertEqual(
			DSASheet.objects.get(slug=response.json()['sheet']['slug']).problems.get().problem,
			existing,
		)
		existing.refresh_from_db()
		self.assertEqual(existing.title, 'Catalog Problem')


class SheetImportParserTests(SimpleTestCase):
	def test_csv_maps_source_headers_and_preserves_search_urls(self):
		upload = SimpleUploadedFile(
			'source-format.csv',
			b'Pattern,Problem Name,LeetCode ID,LeetCode Link\n'
			b'ARRAYS & HASHING,Two Sum,1,https://leetcode.com/problemset/?search=1\n',
			content_type='text/csv',
		)

		_, _, rows = parse_sheet_upload(upload)

		self.assertEqual(rows, [{
			'title': 'Two Sum',
			'description': '',
			'leetcode_id': '1',
			'url': 'https://leetcode.com/problemset/?search=1',
			'difficulty': '',
			'patterns': ['ARRAYS & HASHING'],
			'category': '',
		}])

	def test_csv_does_not_infer_problem_urls_from_titles_or_difficulty(self):
		upload = SimpleUploadedFile(
			'title-and-level.csv',
			b'Question Name,Level\nCatalog Match from Title,Medium\n',
			content_type='text/csv',
		)

		_, _, rows = parse_sheet_upload(upload)

		self.assertEqual(rows[0]['title'], 'Catalog Match from Title')
		self.assertEqual(rows[0]['difficulty'], 'Medium')
		self.assertEqual(rows[0]['url'], '')

	def test_csv_headers_with_different_names_map_to_problem_fields(self):
		upload = SimpleUploadedFile(
			'alternate-headers.csv',
			b'problemName;LCProblem#;problemUrl;difficultyLevel;topicTags;section\nTwo Sum;1;https://leetcode.com/problems/two-sum/;Easy;Arrays|Hashing;Interview Prep\n',
			content_type='text/csv',
		)

		_, _, rows = parse_sheet_upload(upload)

		self.assertEqual(rows[0]['title'], 'Two Sum')
		self.assertEqual(rows[0]['leetcode_id'], '1')
		self.assertEqual(rows[0]['url'], 'https://leetcode.com/problems/two-sum/')
		self.assertEqual(rows[0]['difficulty'], 'Easy')
		self.assertEqual(rows[0]['patterns'], ['Arrays', 'Hashing'])
		self.assertEqual(rows[0]['category'], 'Interview Prep')

	def test_pdf_style_numbered_problem_names_drop_the_list_index(self):
		from revise.sheet_imports import _rows_from_text

		rows = _rows_from_text('11 | K Pairs with Smallest Sums\n')

		self.assertEqual(rows[0]['title'], 'K Pairs with Smallest Sums')
		self.assertEqual(rows[0]['leetcode_id'], '')

	def test_csv_normalizes_markdown_urls_formatted_ids_and_difficulty_abbreviations(self):
		upload = SimpleUploadedFile(
			'common-export-values.csv',
			b'Problem #,Problem Name,Problem Link,Level\n1.0,11 | Two Sum,[Two Sum](https://leetcode.com/problems/two-sum/description/),M\n',
			content_type='text/csv',
		)

		_, _, rows = parse_sheet_upload(upload)

		self.assertEqual(rows[0]['title'], 'Two Sum')
		self.assertEqual(rows[0]['leetcode_id'], '1')
		self.assertEqual(rows[0]['url'], 'https://leetcode.com/problems/two-sum/')
		self.assertEqual(rows[0]['difficulty'], 'Medium')

	def test_json_sheet_metadata_and_problem_rows_are_parsed(self):
		upload = SimpleUploadedFile(
			'practice.json',
			b'{"title":"Study list","description":"A focused list","problems":[{"title":"Two Sum","leetcode_id":1,"url":"https://leetcode.com/problems/two-sum/","difficulty":"Easy"}]}',
			content_type='application/json',
		)

		title, description, rows = parse_sheet_upload(upload)

		self.assertEqual(title, 'Study list')
		self.assertEqual(description, 'A focused list')
		self.assertEqual(rows[0]['leetcode_id'], '1')
		self.assertEqual(rows[0]['url'], 'https://leetcode.com/problems/two-sum/')

	def test_docx_problem_links_are_extracted_as_rows(self):
		document_xml = (
			b'<?xml version="1.0" encoding="UTF-8"?>'
			b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
			b'<w:body><w:p><w:r><w:t>Two Sum https://leetcode.com/problems/two-sum/ Easy</w:t></w:r></w:p></w:body>'
			b'</w:document>'
		)
		data = BytesIO()
		with zipfile.ZipFile(data, 'w') as archive:
			archive.writestr('word/document.xml', document_xml)
		upload = SimpleUploadedFile('practice.docx', data.getvalue())

		_, _, rows = parse_sheet_upload(upload)

		self.assertEqual(rows[0]['url'], 'https://leetcode.com/problems/two-sum/')

	@skipUnless(importlib.util.find_spec('pypdf'), 'pypdf is not installed')
	def test_scanned_pdf_returns_explicit_no_ocr_message(self):
		from pypdf import PdfWriter

		data = BytesIO()
		writer = PdfWriter()
		writer.add_blank_page(width=100, height=100)
		writer.write(data)
		upload = SimpleUploadedFile('scanned.pdf', data.getvalue())

		with self.assertRaisesRegex(SheetImportError, 'Scanned PDFs require OCR'):
			parse_sheet_upload(upload)
