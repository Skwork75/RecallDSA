import difflib
import json
import re
from urllib.parse import parse_qs, urlparse
from datetime import datetime, time, timedelta
from uuid import uuid4
from django.contrib.auth import authenticate
from django.contrib.auth.hashers import check_password
from django.db import transaction
from django.db.models import Avg, Count, Exists, F, Min, OuterRef, Q, Window
from django.db.models.functions import TruncDate
from django.db.models.functions.window import RowNumber
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.throttling import SimpleRateThrottle
from rest_framework_simplejwt.tokens import RefreshToken
from .serializers import (
    AssessmentSerializer,
    AssessmentProblemSerializer,
    ActivityHeatmapDaySerializer,
    CodeSubmissionSerializer,
    ConfidenceTrendDaySerializer,
    PatternSerializer,
    ProblemSerializer,
    ProblemEditorSerializer,
    PatternStrengthResponseSerializer,
    RecommendationSerializer,
    RegisterSerializer,
    ChangePasswordSerializer,
    UserProblemSerializer,
    UserProblemProgressSerializer,
    UserProfileSerializer,
    UserSettingsSerializer,
    UserSerializer,
    DSASheetSerializer,
    DSASheetProblemSerializer,
)
from .models import (
    Assessment,
    AssessmentProblem,
    AssessmentSubmission,
    CodeSubmission,
    LeetCodeSyncedProblem,
    Problem,
    ReviewEvent,
    UserProblem,
    DSASheet,
    DSASheetProblem,
    Pattern,
    ProblemTestCase,
    UserProblemProgress,
    UserSettings,
)
from .execution import (
    ExecutionProviderConfigurationError,
    ExecutionProviderError,
    ExecutionProviderRateLimitError,
    MAX_INPUT_LENGTH,
    MAX_SOURCE_LENGTH,
    RESULT_MARKER,
    execute_python,
    execute_python_tests,
)
from .sm2 import calculate_next_review
from .services import (
    complete_assessment,
    generate_milestone_assessments,
    generate_weekly_assessment,
)
from .integrations import (
    RevisionSheetConfigurationError,
    RevisionSheetGenerationError,
    generate_revision_sheet_content,
)
from .leetcode import LeetCodeError, normalize_leetcode_username, sync_recent_problems, validate_public_profile
from .sheet_imports import MAX_SHEET_ROWS, SheetImportError, parse_sheet_upload
from django.utils import timezone
from rest_framework.response import Response
from rest_framework import status


def next_revision_for(confidence, difficulty, revision_count=0):
    difficulty_bonus = {
        'Easy': 1.0,
        'Medium': 1.35,
        'Hard': 1.7,
    }.get(difficulty, 1.0)

    interval_map = {
        1: 1,
        2: 2,
        3: 4,
        4: 9,
        5: 16,
    }

    base_days = interval_map.get(confidence, 3)
    spaced_days = max(base_days, 3 + revision_count)
    return timezone.now() + timedelta(days=round(spaced_days * difficulty_bonus))

@api_view(["GET", "POST"])
def home(request):
    if request.method == 'POST':
        title = request.data.get('title')
        leetcode_id = request.data.get('leetcode_id')
        link = request.data.get('link')
        difficulty = request.data.get('difficulty')
        if not title or not leetcode_id or not link or not difficulty:
            return Response({'detail': 'title, leetcode_id, link, and difficulty are required.'}, status=status.HTTP_400_BAD_REQUEST)

        pattern_name = request.data.get('pattern') or request.data.get('p_name')
        pattern = None
        if pattern_name:
            pattern, _ = Pattern.objects.get_or_create(p_name=pattern_name)

        problem, created = Problem.objects.get_or_create(
            leetcode_id=leetcode_id,
            defaults={
                'title': title,
                'link': link,
                'difficulty': difficulty,
                'pattern': pattern,
                'description': request.data.get('description', ''),
            },
        )
        if pattern and problem.pattern is None:
            problem.pattern = pattern
            problem.save(update_fields=['pattern'])
        return Response(ProblemSerializer(problem).data, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)

    questions = Problem.objects.select_related('pattern').prefetch_related('patterns').all()
    pattern_values = request.query_params.get('patterns') or request.query_params.get('pattern')
    if pattern_values:
        pattern_slugs = [value.strip() for value in pattern_values.split(',') if value.strip()]
        questions = questions.filter(
            Q(pattern__slug__in=pattern_slugs) | Q(patterns__slug__in=pattern_slugs)
        ).distinct()

    difficulty = request.query_params.get('difficulty')
    if difficulty:
        questions = questions.filter(difficulty__iexact=difficulty)

    search = request.query_params.get('search') or request.query_params.get('title')
    if search:
        questions = questions.filter(title__icontains=search.strip())

    source = request.query_params.get('source')
    if source:
        if source.lower() == 'leetcode':
            questions = questions.filter(link__icontains='leetcode')
        elif source.lower() in ('manual', 'other'):
            questions = questions.exclude(link__icontains='leetcode')

    if request.user.is_authenticated:
        solved_rows = UserProblem.objects.filter(user=request.user, problem=OuterRef('pk'), solved=True)
        questions = questions.annotate(is_solved=Exists(solved_rows))
        status_filter = request.query_params.get('status') or request.query_params.get('solved')
        if status_filter:
            normalized = status_filter.lower()
            if normalized in ('solved', 'true', '1'):
                questions = questions.filter(is_solved=True)
            elif normalized in ('unsolved', 'false', '0'):
                questions = questions.filter(is_solved=False)
    elif (request.query_params.get('status') or request.query_params.get('solved')):
        return Response({'detail': 'Authentication is required to filter solved status.'}, status=status.HTTP_401_UNAUTHORIZED)

    page = request.query_params.get('page')
    if page:
        try:
            page_number = int(page)
            page_size = min(max(int(request.query_params.get('page_size', 20)), 1), 100)
        except (TypeError, ValueError):
            return Response({'detail': 'page and page_size must be integers.'}, status=status.HTTP_400_BAD_REQUEST)
        from django.core.paginator import Paginator
        paginator = Paginator(questions.order_by('id'), page_size)
        if page_number < 1 or page_number > paginator.num_pages:
            return Response({'detail': 'Page is out of range.'}, status=status.HTTP_404_NOT_FOUND)
        page_obj = paginator.get_page(page_number)
        return Response({
            'count': paginator.count,
            'next': page_obj.has_next(),
            'previous': page_obj.has_previous(),
            'results': ProblemSerializer(page_obj.object_list, many=True, context={'request': request}).data,
        })

    serializer = ProblemSerializer(questions.order_by('id'), many=True, context={'request': request})
    return Response(serializer.data)


def _pattern_problem_queryset(pattern):
    return Problem.objects.filter(
        Q(pattern=pattern) | Q(patterns=pattern)
    ).distinct()


@api_view(['GET'])
@permission_classes([AllowAny])
def pattern_list(request):
    search = (request.query_params.get('search') or '').strip()
    patterns = Pattern.objects.all().order_by('category', 'p_name')
    if search:
        patterns = patterns.filter(
            Q(p_name__icontains=search)
            | Q(category__icontains=search)
            | Q(description__icontains=search)
        )

    user = request.user if request.user.is_authenticated else None
    data = []
    for pattern in patterns:
        problems = _pattern_problem_queryset(pattern)
        total = problems.count()
        solved = 0
        if user:
            solved = UserProblem.objects.filter(
                user=user,
                problem__in=problems,
                solved=True,
            ).values('problem').distinct().count()
        distribution = {
            row['difficulty']: row['count']
            for row in problems.values('difficulty').annotate(count=Count('id'))
        }
        data.append({
            **PatternSerializer(pattern).data,
            'name': pattern.p_name,
            'total_questions': total,
            'solved_questions': solved,
            'progress_percentage': round((solved / total * 100), 1) if total else 0,
            'difficulty_distribution': distribution,
        })
    return Response(data)


@api_view(['GET'])
@permission_classes([AllowAny])
def pattern_detail(request, slug):
    pattern = Pattern.objects.filter(slug=slug).first()
    if pattern is None:
        return Response({'detail': 'Pattern not found.'}, status=status.HTTP_404_NOT_FOUND)
    problems = _pattern_problem_queryset(pattern)
    total = problems.count()
    solved = 0
    if request.user.is_authenticated:
        solved = UserProblem.objects.filter(
            user=request.user,
            problem__in=problems,
            solved=True,
        ).values('problem').distinct().count()
    distribution = {
        row['difficulty']: row['count']
        for row in problems.values('difficulty').annotate(count=Count('id'))
    }
    return Response({
        **PatternSerializer(pattern).data,
        'name': pattern.p_name,
        'total_questions': total,
        'solved_questions': solved,
        'progress_percentage': round((solved / total * 100), 1) if total else 0,
        'difficulty_distribution': distribution,
    })


@api_view(['GET'])
@permission_classes([AllowAny])
def pattern_problems(request, slug):
    pattern = Pattern.objects.filter(slug=slug).first()
    if pattern is None:
        return Response({'detail': 'Pattern not found.'}, status=status.HTTP_404_NOT_FOUND)
    problems = _pattern_problem_queryset(pattern).select_related('pattern').prefetch_related('patterns')
    difficulty = request.query_params.get('difficulty')
    if difficulty:
        problems = problems.filter(difficulty__iexact=difficulty)
    search = request.query_params.get('search') or request.query_params.get('title')
    if search:
        problems = problems.filter(title__icontains=search.strip())
    if request.user.is_authenticated:
        solved_rows = UserProblem.objects.filter(user=request.user, problem=OuterRef('pk'), solved=True)
        problems = problems.annotate(is_solved=Exists(solved_rows))
        status_filter = request.query_params.get('status') or request.query_params.get('solved')
        if status_filter:
            normalized = status_filter.lower()
            if normalized in ('solved', 'true', '1'):
                problems = problems.filter(is_solved=True)
            elif normalized in ('unsolved', 'false', '0'):
                problems = problems.filter(is_solved=False)
    elif (request.query_params.get('status') or request.query_params.get('solved')):
        return Response({'detail': 'Authentication is required to filter solved status.'}, status=status.HTTP_401_UNAUTHORIZED)

    problems = problems.order_by('difficulty', 'title')
    try:
        page_number = int(request.query_params.get('page', 1))
        page_size = min(max(int(request.query_params.get('page_size', 20)), 1), 100)
    except (TypeError, ValueError):
        return Response({'detail': 'page and page_size must be integers.'}, status=status.HTTP_400_BAD_REQUEST)
    from django.core.paginator import Paginator
    paginator = Paginator(problems, page_size)
    if page_number < 1 or page_number > paginator.num_pages:
        return Response({'detail': 'Page is out of range.'}, status=status.HTTP_404_NOT_FOUND)
    page_obj = paginator.get_page(page_number)
    return Response({
        'count': paginator.count,
        'next': page_obj.has_next(),
        'previous': page_obj.has_previous(),
        'results': ProblemSerializer(page_obj.object_list, many=True, context={'request': request}).data,
    })


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def pattern_progress(request):
    data = []
    for pattern in Pattern.objects.all().order_by('category', 'p_name'):
        problems = _pattern_problem_queryset(pattern)
        total = problems.count()
        solved = UserProblem.objects.filter(
            user=request.user,
            problem__in=problems,
            solved=True,
        ).values('problem').distinct().count()
        data.append({
            'id': pattern.id,
            'name': pattern.p_name,
            'slug': pattern.slug,
            'category': pattern.category,
            'total_questions': total,
            'solved_questions': solved,
            'progress_percentage': round((solved / total * 100), 1) if total else 0,
        })
    overall_total = Problem.objects.count()
    overall_solved = UserProblem.objects.filter(user=request.user, solved=True).values('problem').distinct().count()
    return Response({
        'patterns': data,
        'total_patterns': Pattern.objects.count(),
        'total_questions': overall_total,
        'problems_completed': overall_solved,
        'overall_progress_percentage': round((overall_solved / overall_total * 100), 1) if overall_total else 0,
    })


@api_view(['GET'])
@permission_classes([AllowAny])
def problem_detail(request, problem_id):
    problem = Problem.objects.filter(id=problem_id).select_related('pattern').prefetch_related('patterns').first()
    if problem is None:
        return Response({'detail': 'Problem not found.'}, status=status.HTTP_404_NOT_FOUND)
    if request.user.is_authenticated:
        solved_rows = UserProblem.objects.filter(user=request.user, problem=problem, solved=True)
        problem.is_solved = solved_rows.exists()
    else:
        problem.is_solved = False
    return Response(ProblemSerializer(problem, context={'request': request}).data)


def _execution_config_error(config):
    mode = config.get('mode')
    if mode == 'stdio':
        return None
    if mode == 'design' and config.get('class_name'):
        return None
    if mode == 'function' and config.get('function_name'):
        return None
    return 'This problem does not have a complete Python execution configuration yet.'


class CodeExecutionThrottle(SimpleRateThrottle):
    scope = 'code_execution'

    def get_cache_key(self, request, view):
        if not request.user.is_authenticated:
            return None
        return self.cache_format % {
            'scope': self.scope,
            'ident': request.user.pk,
        }


def _same_execution_output(expected, actual, mode):
    if mode == 'stdio':
        return ' '.join(str(expected).split()) == ' '.join(str(actual).split())
    return json.dumps(expected, sort_keys=True, separators=(',', ':'), ensure_ascii=False) == json.dumps(
        actual,
        sort_keys=True,
        separators=(',', ':'),
        ensure_ascii=False,
    )


def _run_execution_case(problem, source_code, input_data, expected_output=None, is_hidden=False):
    result = execute_python(source_code, problem.execution_config, input_data)
    if result['status'] != 'completed':
        outcome = {
            'status': result['status'],
            'runtime_ms': result.get('runtime_ms'),
            'memory_kb': result.get('memory_kb'),
        }
        if is_hidden:
            outcome['error'] = {
                'type': result['status'],
                'message': 'Execution failed on a hidden test case.',
            }
        elif result['status'] == 'syntax_error':
            outcome['error'] = {
                'type': 'SyntaxError',
                'message': (result.get('compile_output') or result.get('stderr') or result.get('message') or 'Invalid Python syntax.')[:2000],
            }
        elif result['status'] != 'wrong_answer':
            outcome['error'] = {
                'type': result['status'],
                'message': (result.get('stderr') or result.get('compile_output') or result.get('message') or 'The execution provider could not run this test.')[:2000],
            }
        if not is_hidden and result['status'] == 'wrong_answer':
            outcome['error'] = {'type': 'Execution Error', 'message': 'The provider could not execute this test.'}
        return outcome

    marker_line = next(
        (line[len(RESULT_MARKER):] for line in reversed(result['stdout'].splitlines()) if line.startswith(RESULT_MARKER)),
        None,
    )
    if marker_line is None:
        return {
            'status': 'execution_error',
            'runtime_ms': result.get('runtime_ms'),
            'memory_kb': result.get('memory_kb'),
            'error': {'type': 'Execution Error', 'message': 'The runner returned no result. Check that the submitted program does not terminate the process.'},
        }
    try:
        runner_result = json.loads(marker_line)
    except json.JSONDecodeError:
        return {
            'status': 'execution_error',
            'runtime_ms': result.get('runtime_ms'),
            'memory_kb': result.get('memory_kb'),
            'error': {'type': 'Execution Error', 'message': 'The runner returned an invalid result.'},
        }

    if 'error' in runner_result:
        error = runner_result['error']
        error_type = error.get('type', 'RuntimeError')
        return {
            'status': 'syntax_error' if error_type == 'SyntaxError' else 'runtime_error',
            'runtime_ms': result.get('runtime_ms'),
            'memory_kb': result.get('memory_kb'),
            'error': {
                'type': error_type,
                'message': 'Execution failed on a hidden test case.' if is_hidden else error.get('message', 'The submitted code raised an exception.')[:2000],
                'line': error.get('line'),
            },
        }

    actual = runner_result.get('result')
    passed = expected_output is None or _same_execution_output(
        expected_output,
        actual,
        problem.execution_config.get('mode'),
    )
    outcome = {
        'status': 'accepted' if passed else 'wrong_answer',
        'runtime_ms': result.get('runtime_ms'),
        'memory_kb': result.get('memory_kb'),
    }
    if not is_hidden:
        outcome['your_output'] = actual
        if expected_output is not None:
            outcome['expected_output'] = expected_output
        if not passed:
            outcome['error'] = {
                'type': 'Wrong Answer',
                'message': 'Your output did not match the expected output.',
            }
    elif not passed:
        outcome['message'] = 'Hidden test case failed. Your solution produced an incorrect output.'
    return outcome


def _run_judged_case(problem, provider_result, expected_output, is_hidden=False):
    status_map = {
        'accepted': 'accepted',
        'wrong_answer': 'wrong_answer',
        'compilation_error': 'syntax_error',
        'time_limit_exceeded': 'time_limit_exceeded',
        'memory_limit_exceeded': 'memory_limit_exceeded',
        'runtime_error': 'runtime_error',
        'internal_error': 'execution_error',
        'output_limit_exceeded': 'execution_error',
        'skipped': 'execution_error',
    }
    provider_status = provider_result.get('status', 'internal_error')
    error_output = provider_result.get('error') or ''
    output = provider_result.get('output') or ''
    outcome = {
        'status': status_map.get(provider_status, 'execution_error'),
        'runtime_ms': provider_result.get('runtime_ms'),
        'memory_kb': provider_result.get('memory_kb'),
    }
    if is_hidden and provider_status == 'accepted':
        outcome['message'] = 'Hidden test case passed.'
        return outcome

    marker_line = next(
        (line[len(RESULT_MARKER):] for line in reversed(output.splitlines()) if line.startswith(RESULT_MARKER)),
        None,
    )
    runner_result = None
    if marker_line is not None:
        try:
            runner_result = json.loads(marker_line)
        except json.JSONDecodeError:
            outcome['status'] = 'execution_error'

    runner_error = runner_result.get('error') if isinstance(runner_result, dict) else None
    if isinstance(runner_error, dict):
        error_type = runner_error.get('type', 'RuntimeError')
        outcome['status'] = 'syntax_error' if error_type in ('SyntaxError', 'IndentationError') else 'runtime_error'
        if is_hidden:
            outcome['error'] = {
                'type': outcome['status'],
                'message': 'Execution failed on a hidden test case.',
            }
        else:
            outcome['error'] = {
                'type': error_type,
                'message': str(runner_error.get('message') or 'The submitted code raised an exception.')[:2000],
                'line': runner_error.get('line'),
            }
        return outcome

    if provider_status == 'accepted':
        if not isinstance(runner_result, dict) or 'result' not in runner_result:
            outcome['status'] = 'execution_error'
            if not is_hidden:
                outcome['error'] = {
                    'type': 'Execution Error',
                    'message': 'The runner returned no result for this test.',
                }
            return outcome
        actual = runner_result['result']
        passed = _same_execution_output(
            expected_output,
            actual,
            problem.execution_config.get('mode'),
        )
        if passed:
            outcome['status'] = 'accepted'
        else:
            outcome['status'] = 'wrong_answer'
        if not is_hidden:
            outcome['your_output'] = actual
            outcome['expected_output'] = expected_output
            if not passed:
                outcome['error'] = {
                    'type': 'Wrong Answer',
                    'message': 'Your output did not match the expected output.',
                }
        elif not passed:
            outcome['message'] = 'Hidden test case failed. Your solution produced an incorrect output.'
    elif is_hidden:
        outcome['error'] = {
            'type': outcome['status'],
            'message': 'Execution failed on a hidden test case.',
        }
    elif outcome['status'] == 'wrong_answer':
        if isinstance(runner_result, dict) and 'result' in runner_result:
            outcome['your_output'] = runner_result['result']
            outcome['expected_output'] = expected_output
        outcome['error'] = {
            'type': 'Wrong Answer',
            'message': 'Your output did not match the expected output.',
        }
    else:
        failure_messages = {
            'time_limit_exceeded': 'Execution exceeded the allowed time limit.',
            'memory_limit_exceeded': 'Execution exceeded the allowed memory limit.',
        }
        outcome['error'] = {
            'type': outcome['status'],
            'message': (
                failure_messages.get(provider_status)
                or error_output
                or 'The execution provider could not run this test.'
            )[:2000],
        }
    return outcome


def _process_code_request(request, problem_id, mode):
    try:
        problem = Problem.objects.get(pk=problem_id)
    except Problem.DoesNotExist:
        return Response({'detail': 'Problem not found.'}, status=status.HTTP_404_NOT_FOUND)

    source_code = request.data.get('code')
    if not isinstance(source_code, str) or not source_code.strip():
        return Response({'code': ['Provide Python source code.']}, status=status.HTTP_400_BAD_REQUEST)
    if len(source_code) > MAX_SOURCE_LENGTH:
        return Response({'code': [f'Code must be {MAX_SOURCE_LENGTH} characters or fewer.']}, status=status.HTTP_400_BAD_REQUEST)

    config = problem.execution_config if isinstance(problem.execution_config, dict) else {}
    config_error = _execution_config_error(config)
    if config_error:
        return Response({'detail': config_error}, status=status.HTTP_409_CONFLICT)

    case_results = []
    total_runtime = 0
    memory_used = None
    if mode in (CodeSubmission.Mode.RUN, CodeSubmission.Mode.SUBMIT):
        if mode == CodeSubmission.Mode.RUN:
            cases = list(problem.test_cases.filter(case_type=ProblemTestCase.CaseType.SAMPLE))
        else:
            cases = list(problem.test_cases.all())
            sample_count = sum(case.case_type == ProblemTestCase.CaseType.SAMPLE for case in cases)
            hidden_count = sum(case.case_type == ProblemTestCase.CaseType.HIDDEN for case in cases)
            if not problem.starter_code.strip() or sample_count < 2 or hidden_count < 1:
                return Response({
                    'detail': 'This problem is not ready for submission. It needs a Python starter template, two sample cases, and one hidden case.'
                }, status=status.HTTP_409_CONFLICT)
        if not cases:
            return Response({'detail': 'No visible sample test cases are configured for this problem.'}, status=status.HTTP_409_CONFLICT)
        judged_results = execute_python_tests(
            source_code,
            config,
            [
                {
                    'input_data': test_case.input_data,
                    'expected_output': test_case.expected_output,
                    'is_hidden': test_case.case_type == ProblemTestCase.CaseType.HIDDEN,
                }
                for test_case in cases
            ],
        )
        for case_number, (test_case, judged_result) in enumerate(zip(cases, judged_results), start=1):
            hidden = test_case.case_type == ProblemTestCase.CaseType.HIDDEN
            outcome = _run_judged_case(
                problem,
                judged_result,
                test_case.expected_output,
                is_hidden=hidden,
            )
            total_runtime += outcome.get('runtime_ms') or 0
            memory_used = max(memory_used or 0, outcome.get('memory_kb') or 0) or None
            case_results.append({
                'case': case_number,
                'name': 'Hidden test case' if hidden else test_case.name or f'Sample {case_number}',
                'is_hidden': hidden,
                **outcome,
            })
            if hidden and outcome['status'] == 'accepted':
                case_results[-1]['message'] = 'Hidden test case passed.'
    elif mode == CodeSubmission.Mode.CUSTOM:
        if 'input_data' not in request.data:
            return Response({'input_data': ['Provide custom input.']}, status=status.HTTP_400_BAD_REQUEST)
        input_data = request.data['input_data']
        if isinstance(input_data, str):
            input_length = len(input_data)
        else:
            input_length = len(json.dumps(input_data, ensure_ascii=False))
        if input_length > MAX_INPUT_LENGTH:
            return Response({'input_data': [f'Input must be {MAX_INPUT_LENGTH} characters or fewer.']}, status=status.HTTP_400_BAD_REQUEST)
        if config.get('mode') == 'stdio' and not isinstance(input_data, str):
            return Response({'input_data': ['Standard input mode requires text input.']}, status=status.HTTP_400_BAD_REQUEST)
        if config.get('mode') != 'stdio' and isinstance(input_data, str):
            try:
                input_data = json.loads(input_data)
            except json.JSONDecodeError:
                return Response({'input_data': ['Enter valid JSON input for this function.']}, status=status.HTTP_400_BAD_REQUEST)
        outcome = _run_execution_case(problem, source_code, input_data)
        if outcome['status'] == 'accepted':
            outcome['status'] = 'executed'
            outcome['message'] = 'Custom input executed; no expected output was compared.'
        total_runtime += outcome.get('runtime_ms') or 0
        memory_used = outcome.get('memory_kb')
        case_results.append({'case': 1, 'name': 'Custom input', 'is_hidden': False, **outcome})
    failure_status = next(
        (case['status'] for case in case_results if case['status'] not in ('accepted', 'executed')),
        None,
    )
    if failure_status:
        overall_status = failure_status
    elif mode == CodeSubmission.Mode.RUN:
        overall_status = CodeSubmission.Status.SAMPLES_PASSED
    elif mode == CodeSubmission.Mode.CUSTOM:
        overall_status = CodeSubmission.Status.EXECUTED
    else:
        overall_status = CodeSubmission.Status.ACCEPTED
    with transaction.atomic():
        submission = CodeSubmission.objects.create(
            user=request.user,
            problem=problem,
            source_code=source_code,
            mode=mode,
            status=overall_status,
            runtime_ms=total_runtime,
            memory_kb=memory_used,
            results=case_results,
        )
        if mode == CodeSubmission.Mode.SUBMIT and overall_status == CodeSubmission.Status.ACCEPTED:
            progress, created = UserProblem.objects.get_or_create(
                user=request.user,
                problem=problem,
                defaults={'solved': True},
            )
            if not created and not progress.solved:
                progress.solved = True
                progress.save(update_fields=['solved'])

    return Response({
        **CodeSubmissionSerializer(submission).data,
        'all_passed': overall_status == CodeSubmission.Status.ACCEPTED,
    })


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def problem_editor(request, problem_id):
    problem = Problem.objects.filter(pk=problem_id).prefetch_related('test_cases').first()
    if problem is None:
        return Response({'detail': 'Problem not found.'}, status=status.HTTP_404_NOT_FOUND)
    return Response(ProblemEditorSerializer(problem).data)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@throttle_classes([CodeExecutionThrottle])
def run_problem_code(request, problem_id):
    try:
        return _process_code_request(request, problem_id, CodeSubmission.Mode.RUN)
    except ExecutionProviderConfigurationError as error:
        return Response({'detail': str(error)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
    except ExecutionProviderRateLimitError as error:
        headers = {'Retry-After': str(error.retry_after)} if error.retry_after else None
        return Response({'detail': str(error)}, status=status.HTTP_429_TOO_MANY_REQUESTS, headers=headers)
    except ExecutionProviderError as error:
        return Response({'detail': str(error)}, status=status.HTTP_502_BAD_GATEWAY)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@throttle_classes([CodeExecutionThrottle])
def run_custom_problem_code(request, problem_id):
    try:
        return _process_code_request(request, problem_id, CodeSubmission.Mode.CUSTOM)
    except ExecutionProviderConfigurationError as error:
        return Response({'detail': str(error)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
    except ExecutionProviderRateLimitError as error:
        headers = {'Retry-After': str(error.retry_after)} if error.retry_after else None
        return Response({'detail': str(error)}, status=status.HTTP_429_TOO_MANY_REQUESTS, headers=headers)
    except ExecutionProviderError as error:
        return Response({'detail': str(error)}, status=status.HTTP_502_BAD_GATEWAY)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@throttle_classes([CodeExecutionThrottle])
def submit_problem_code(request, problem_id):
    try:
        return _process_code_request(request, problem_id, CodeSubmission.Mode.SUBMIT)
    except ExecutionProviderConfigurationError as error:
        return Response({'detail': str(error)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
    except ExecutionProviderRateLimitError as error:
        headers = {'Retry-After': str(error.retry_after)} if error.retry_after else None
        return Response({'detail': str(error)}, status=status.HTTP_429_TOO_MANY_REQUESTS, headers=headers)
    except ExecutionProviderError as error:
        return Response({'detail': str(error)}, status=status.HTTP_502_BAD_GATEWAY)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def problem_code_submissions(request, problem_id):
    if not Problem.objects.filter(pk=problem_id).exists():
        return Response({'detail': 'Problem not found.'}, status=status.HTTP_404_NOT_FOUND)
    submissions = CodeSubmission.objects.filter(
        user=request.user,
        problem_id=problem_id,
    )[:50]
    return Response(CodeSubmissionSerializer(submissions, many=True).data)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def tracked_problems(request):
    recently_synced_at = dict(
        LeetCodeSyncedProblem.objects.filter(user=request.user)
        .values_list('problem_id', 'accepted_at')
    )
    progress_items = UserProblemProgress.objects.filter(
        user=request.user,
        is_tracked=True,
    ).select_related('problem__pattern').prefetch_related('problem__patterns')

    return Response([
        {
            'id': progress.id,
            'problem': ProblemSerializer(progress.problem).data,
            'confidence_rating': progress.confidence_rating,
            'interval': progress.interval,
            'next_review_date': progress.next_review_date,
            'last_reviewed_at': progress.last_reviewed_at,
            'source': progress.source,
            'recently_synced': progress.problem_id in recently_synced_at,
            'accepted_at': recently_synced_at.get(progress.problem_id),
        }
        for progress in progress_items
    ])


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def generate_revision_sheet(request):
    problem_ids = request.data.get('problem_ids')
    if (
        not isinstance(problem_ids, list)
        or not 1 <= len(problem_ids) <= 5
        or any(type(problem_id) is not int or problem_id < 1 for problem_id in problem_ids)
        or len(set(problem_ids)) != len(problem_ids)
    ):
        return Response(
            {'detail': 'Select between 1 and 5 unique tracked problems.'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    tracked_problems_by_id = {
        problem.id: problem
        for problem in Problem.objects.filter(
            sm2_progress__user=request.user,
            sm2_progress__is_tracked=True,
            id__in=problem_ids,
        ).distinct()
    }
    if set(tracked_problems_by_id) != set(problem_ids):
        return Response(
            {'detail': 'One or more selected problems are not in your tracked list.'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    problems = [
        {
            'id': problem.id,
            'title': problem.title,
            'leetcode_id': problem.leetcode_id,
            'difficulty': problem.difficulty,
            'description': problem.description,
        }
        for problem in (tracked_problems_by_id[problem_id] for problem_id in problem_ids)
    ]
    try:
        generated_problems = generate_revision_sheet_content(problems)
    except RevisionSheetConfigurationError as error:
        return Response({'detail': str(error)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
    except RevisionSheetGenerationError as error:
        return Response({'detail': str(error)}, status=status.HTTP_502_BAD_GATEWAY)

    return Response({'problems': generated_problems})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def add_problem_by_id(request):
    from .integrations import fetch_problem_metadata_by_id

    raw_id = request.data.get('leetcode_id')
    id_text = str(raw_id).strip() if not isinstance(raw_id, bool) else ''
    if not id_text.isdigit() or len(id_text) > 10:
        return Response(
            {'leetcode_id': ['Enter a valid LeetCode problem number.']},
            status=status.HTTP_400_BAD_REQUEST,
        )
    leetcode_id = int(id_text)
    if not 1 <= leetcode_id <= 2147483647:
        return Response(
            {'leetcode_id': ['Enter a valid LeetCode problem number.']},
            status=status.HTTP_400_BAD_REQUEST,
        )

    raw_confidence = request.data.get('initial_confidence', 3)
    if isinstance(raw_confidence, bool):
        return Response(
            {'initial_confidence': ['Choose a confidence rating from 1 to 5.']},
            status=status.HTTP_400_BAD_REQUEST,
        )
    try:
        confidence = int(raw_confidence)
    except (TypeError, ValueError):
        return Response(
            {'initial_confidence': ['Choose a confidence rating from 1 to 5.']},
            status=status.HTTP_400_BAD_REQUEST,
        )
    if not 1 <= confidence <= 5:
        return Response(
            {'initial_confidence': ['Choose a confidence rating from 1 to 5.']},
            status=status.HTTP_400_BAD_REQUEST,
        )

    problem = Problem.objects.filter(leetcode_id=leetcode_id).first()
    metadata = None
    if problem is None:
        try:
            metadata = fetch_problem_metadata_by_id(leetcode_id)
        except LookupError as error:
            return Response({'detail': str(error)}, status=status.HTTP_404_NOT_FOUND)
        except (ValueError, OSError) as error:
            return Response({'detail': str(error)}, status=status.HTTP_502_BAD_GATEWAY)

    progress, created, reactivated = _persist_problem_progress(
        user=request.user,
        slug=problem.slug if problem else metadata['slug'],
        metadata=metadata,
        confidence=confidence,
        notes='',
    )
    return Response(
        {
            **UserProblemProgressSerializer(
                progress,
                context={'request': request},
            ).data,
            'added': created or reactivated,
        },
        status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
    )


@api_view(['DELETE'])
@permission_classes([IsAuthenticated])
def untrack_problem(request, progress_id):
    progress = UserProblemProgress.objects.filter(
        id=progress_id,
        user=request.user,
        is_tracked=True,
    ).first()
    if progress is None:
        return Response(
            {'detail': 'This problem is not in your tracked list.'},
            status=status.HTTP_404_NOT_FOUND,
        )
    progress.is_tracked = False
    progress.save(update_fields=['is_tracked', 'updated_at'])
    return Response(status=status.HTTP_204_NO_CONTENT)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def preview_problem_from_url(request):
    from .integrations import fetch_problem_metadata, parse_leetcode_url

    try:
        slug = parse_leetcode_url(request.data.get('url'))
    except ValueError as error:
        return Response({'url': [str(error)]}, status=status.HTTP_400_BAD_REQUEST)

    existing_problem = Problem.objects.filter(slug=slug).first()
    if existing_problem:
        metadata = {
            'title': existing_problem.title,
            'slug': existing_problem.slug,
            'leetcode_id': existing_problem.leetcode_id,
            'difficulty': existing_problem.difficulty,
            'description': existing_problem.description,
            'pattern_names': list(existing_problem.patterns.values_list('p_name', flat=True)),
        }
        tracked = UserProblemProgress.objects.filter(
            user=request.user,
            problem=existing_problem,
            is_tracked=True,
        ).exists()
        return Response({**metadata, 'is_tracked': tracked})

    try:
        metadata = fetch_problem_metadata(slug)
    except LookupError as error:
        return Response({'detail': str(error)}, status=status.HTTP_404_NOT_FOUND)
    except (ValueError, OSError) as error:
        return Response({'detail': str(error)}, status=status.HTTP_502_BAD_GATEWAY)

    return Response({**metadata, 'is_tracked': False})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def add_problem_from_url(request):
    from .integrations import fetch_problem_metadata, parse_leetcode_url

    try:
        slug = parse_leetcode_url(request.data.get('url'))
    except ValueError as error:
        return Response({'url': [str(error)]}, status=status.HTTP_400_BAD_REQUEST)

    confidence = request.data.get('initial_confidence', 3)
    if isinstance(confidence, bool):
        return Response(
            {'initial_confidence': ['Choose a confidence rating from 1 to 5.']},
            status=status.HTTP_400_BAD_REQUEST,
        )
    try:
        confidence = int(confidence)
    except (TypeError, ValueError):
        return Response(
            {'initial_confidence': ['Choose a confidence rating from 1 to 5.']},
            status=status.HTTP_400_BAD_REQUEST,
        )
    if not 1 <= confidence <= 5:
        return Response(
            {'initial_confidence': ['Choose a confidence rating from 1 to 5.']},
            status=status.HTTP_400_BAD_REQUEST,
        )

    notes = request.data.get('notes', '')
    if not isinstance(notes, str) or len(notes) > 10000:
        return Response(
            {'notes': ['Notes must be text no longer than 10,000 characters.']},
            status=status.HTTP_400_BAD_REQUEST,
        )

    problem = Problem.objects.filter(slug=slug).first()
    metadata = None
    if problem is None:
        try:
            metadata = fetch_problem_metadata(slug)
        except LookupError as error:
            return Response({'detail': str(error)}, status=status.HTTP_404_NOT_FOUND)
        except (ValueError, OSError) as error:
            return Response({'detail': str(error)}, status=status.HTTP_502_BAD_GATEWAY)

        title_override = request.data.get('title')
        difficulty_override = request.data.get('difficulty')
        pattern_overrides = request.data.get('pattern_names')
        if title_override is not None:
            if not isinstance(title_override, str) or not title_override.strip():
                return Response({'title': ['Enter a problem title.']}, status=status.HTTP_400_BAD_REQUEST)
            metadata['title'] = title_override.strip()[:255]
        if difficulty_override is not None:
            if difficulty_override not in ('Easy', 'Medium', 'Hard'):
                return Response({'difficulty': ['Choose Easy, Medium, or Hard.']}, status=status.HTTP_400_BAD_REQUEST)
            metadata['difficulty'] = difficulty_override
        if pattern_overrides is not None:
            if (
                not isinstance(pattern_overrides, list)
                or any(not isinstance(name, str) or not name.strip() for name in pattern_overrides)
            ):
                return Response({'pattern_names': ['Patterns must be a list of non-empty names.']}, status=status.HTTP_400_BAD_REQUEST)
            metadata['pattern_names'] = list(dict.fromkeys(
                name.strip()[:100] for name in pattern_overrides
            ))[:10]

    progress, created, reactivated = _persist_problem_progress(
        user=request.user,
        slug=slug,
        metadata=metadata,
        confidence=confidence,
        notes=notes,
    )

    return Response(
        {
            **UserProblemProgressSerializer(
                progress,
                context={'request': request},
            ).data,
            'added': created or reactivated,
        },
        status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
    )


@transaction.atomic
def _persist_problem_progress(user, slug, metadata, confidence, notes):
    problem = Problem.objects.select_for_update().filter(slug=slug).first()
    if problem is None and metadata:
        problem = Problem.objects.select_for_update().filter(
            leetcode_id=metadata['leetcode_id'],
        ).first()
        if problem is None:
            pattern_names = metadata['pattern_names']
            primary_pattern = Pattern.objects.filter(
                p_name__iexact=pattern_names[0],
            ).first() if pattern_names else None
            if pattern_names and primary_pattern is None:
                primary_pattern = Pattern.objects.create(p_name=pattern_names[0])

            problem, _ = Problem.objects.get_or_create(
                slug=slug,
                defaults={
                    'title': metadata['title'],
                    'leetcode_id': metadata['leetcode_id'],
                    'link': f'https://leetcode.com/problems/{slug}/',
                    'difficulty': metadata['difficulty'],
                    'description': metadata['description'],
                    'pattern': primary_pattern,
                },
            )
        for pattern_name in metadata['pattern_names']:
            pattern, _ = Pattern.objects.get_or_create(p_name=pattern_name)
            problem.patterns.add(pattern)

    progress, created = UserProblemProgress.objects.get_or_create(
        user=user,
        problem=problem,
        defaults={
            'source': 'manual',
            'notes': notes,
            'confidence_rating': confidence,
            'is_tracked': True,
        },
    )
    reactivated = not created and not progress.is_tracked
    changed_fields = []
    if reactivated:
        progress.is_tracked = True
        progress.source = 'manual'
        changed_fields.extend(['is_tracked', 'source'])
    if notes and not created:
        progress.notes = notes
        changed_fields.append('notes')
    if changed_fields:
        progress.save(update_fields=[*changed_fields, 'updated_at'])
    if created or reactivated:
        generate_milestone_assessments(user)
    return progress, created, reactivated


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def dsasheets(request):
    sheets = DSASheet.objects.annotate(
        sheet_problem_count=Count('problems', distinct=True),
        sheet_tracked_count=Count(
            'problems',
            filter=Q(
                problems__problem__sm2_progress__user=request.user,
                problems__problem__sm2_progress__is_tracked=True,
            ),
            distinct=True,
        ),
    ).filter(
        Q(source_type=DSASheet.SourceType.CURATED)
        | Q(owner=request.user)
        | Q(visibility=DSASheet.Visibility.PUBLIC)
    ).exclude(owner__isnull=True, sheet_problem_count=0).distinct()
    if request.query_params.get('featured', '').lower() in ('1', 'true'):
        sheets = sheets.filter(is_featured=True)
    sheet_filter = request.query_params.get('filter')
    if sheet_filter == 'curated':
        sheets = sheets.filter(source_type=DSASheet.SourceType.CURATED)
    elif sheet_filter == 'mine':
        sheets = sheets.filter(owner=request.user)
    elif sheet_filter == 'public':
        sheets = sheets.filter(visibility=DSASheet.Visibility.PUBLIC)
    search = request.query_params.get('search', '').strip()
    if search:
        sheets = sheets.filter(Q(title__icontains=search) | Q(description__icontains=search))
    return Response(DSASheetSerializer(sheets, many=True, context={'request': request}).data)


def _visible_dsasheets(user):
    return DSASheet.objects.filter(
        Q(source_type=DSASheet.SourceType.CURATED)
        | Q(owner=user)
        | Q(visibility=DSASheet.Visibility.PUBLIC)
    )


def _get_visible_dsasheet(user, slug):
    return _visible_dsasheets(user).filter(slug=slug).filter(
        Q(owner__isnull=False) | Q(problems__isnull=False)
    ).distinct().first()


def _get_owned_dsasheet(user, slug):
    return DSASheet.objects.filter(
        slug=slug,
        owner=user,
        source_type=DSASheet.SourceType.USER_UPLOADED,
    ).first()


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def dsasheet_detail(request, slug):
    sheet = _get_visible_dsasheet(request.user, slug)
    if sheet is None:
        return Response({'detail': 'Sheet not found.'}, status=status.HTTP_404_NOT_FOUND)
    sheet = DSASheet.objects.annotate(
        sheet_problem_count=Count('problems', distinct=True),
        sheet_tracked_count=Count(
            'problems',
            filter=Q(
                problems__problem__sm2_progress__user=request.user,
                problems__problem__sm2_progress__is_tracked=True,
            ),
            distinct=True,
        ),
    ).get(pk=sheet.pk)

    is_tracked_by_user = UserProblemProgress.objects.filter(
        user=request.user,
        problem_id=OuterRef('problem_id'),
        is_tracked=True,
    )
    serialized_problems = DSASheetProblemSerializer(
        sheet.problems.select_related('problem__pattern').prefetch_related(
            'problem__patterns',
        ).annotate(is_tracked_by_user=Exists(is_tracked_by_user)),
        many=True,
        context={'request': request},
    ).data
    grouped = {}
    for item in serialized_problems:
        pattern = item['problem'].get('pattern') or {}
        category = item['category'] or pattern.get('p_name') or 'Uncategorized'
        grouped.setdefault(category, []).append(item)

    return Response({
        **DSASheetSerializer(sheet, context={'request': request}).data,
        'categories': [
            {'name': category, 'problems': problems}
            for category, problems in grouped.items()
        ],
    })


def _track_sheet_problems(user, problems):
    added = 0
    for problem in problems:
        _, was_created = UserProblemProgress.objects.get_or_create(
            user=user,
            problem=problem,
            defaults={
                'is_tracked': True,
                'source': 'sheet',
                'easiness_factor': 2.5,
                'interval': 0,
                'repetition_number': 0,
            },
        )
        if was_created:
            added += 1
        else:
            added += UserProblemProgress.objects.filter(user=user, problem=problem, is_tracked=False).update(
                is_tracked=True,
                source='sheet',
                updated_at=timezone.now(),
            )
    if added:
        generate_milestone_assessments(user)
    return added


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def track_all_sheet_problems(request, slug):
    sheet = _get_visible_dsasheet(request.user, slug)
    if sheet is None:
        return Response({'detail': 'Sheet not found.'}, status=status.HTTP_404_NOT_FOUND)

    problems = Problem.objects.filter(sheets__sheet=sheet).distinct()
    added_count = _track_sheet_problems(request.user, problems)
    return Response({
        'added_count': added_count,
        'already_tracked_count': problems.count() - added_count,
        'total_count': problems.count(),
    })


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def track_selected_sheet_problems(request, slug):
    sheet = _get_visible_dsasheet(request.user, slug)
    if sheet is None:
        return Response({'detail': 'Sheet not found.'}, status=status.HTTP_404_NOT_FOUND)

    problem_ids = request.data.get('problem_ids')
    if not isinstance(problem_ids, list) or not problem_ids:
        return Response({'detail': 'problem_ids must be a non-empty list.'}, status=status.HTTP_400_BAD_REQUEST)
    if any(not isinstance(problem_id, int) or isinstance(problem_id, bool) for problem_id in problem_ids):
        return Response({'detail': 'problem_ids must contain integer IDs.'}, status=status.HTTP_400_BAD_REQUEST)

    problems = Problem.objects.filter(sheets__sheet=sheet, id__in=set(problem_ids)).distinct()
    if problems.count() != len(set(problem_ids)):
        return Response({'detail': 'One or more problems are not part of this sheet.'}, status=status.HTTP_400_BAD_REQUEST)

    added_count = _track_sheet_problems(request.user, problems)
    return Response({
        'added_count': added_count,
        'already_tracked_count': problems.count() - added_count,
        'total_count': problems.count(),
    })


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def create_dsasheet(request):
    name = (request.data.get('title') or request.data.get('name') or '').strip()
    if not name:
        return Response({'detail': 'A sheet title is required.'}, status=status.HTTP_400_BAD_REQUEST)
    visibility = request.data.get('visibility', DSASheet.Visibility.PRIVATE)
    if visibility not in DSASheet.Visibility.values:
        return Response({'detail': 'visibility must be private or public.'}, status=status.HTTP_400_BAD_REQUEST)

    sheet = DSASheet.objects.create(
        title=name,
        description=request.data.get('description', ''),
        owner=request.user,
        author='My Sheet',
        source_type=DSASheet.SourceType.USER_UPLOADED,
        visibility=visibility,
    )
    return Response(DSASheetSerializer(sheet, context={'request': request}).data, status=status.HTTP_201_CREATED)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def add_problem_to_sheet(request, sheet_id):
    sheet = DSASheet.objects.filter(
        id=sheet_id,
        owner=request.user,
        source_type=DSASheet.SourceType.USER_UPLOADED,
    ).first()
    if sheet is None:
        return Response({'detail': 'Sheet not found.'}, status=status.HTTP_404_NOT_FOUND)

    problem_id = request.data.get('problem_id')
    if not problem_id:
        return Response({'detail': 'A problem_id is required.'}, status=status.HTTP_400_BAD_REQUEST)

    try:
        problem = Problem.objects.get(id=problem_id)
    except Problem.DoesNotExist:
        return Response({'detail': 'Problem not found.'}, status=status.HTTP_404_NOT_FOUND)

    item, created = DSASheetProblem.objects.get_or_create(sheet=sheet, problem=problem)
    if created:
        sheet.total_problems = sheet.problems.count()
        sheet.save(update_fields=['total_problems'])
    return Response({
        'created': created,
        'sheet_id': sheet.id,
        'problem_id': problem.id,
    }, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)


@api_view(['PATCH'])
@permission_classes([IsAuthenticated])
def edit_dsasheet(request, slug):
    sheet = _get_owned_dsasheet(request.user, slug)
    if sheet is None:
        return Response({'detail': 'Sheet not found or you do not own it.'}, status=status.HTTP_404_NOT_FOUND)
    title = request.data.get('title', sheet.title)
    description = request.data.get('description', sheet.description)
    visibility = request.data.get('visibility', sheet.visibility)
    if not isinstance(title, str) or not title.strip() or len(title.strip()) > 255:
        return Response({'detail': 'title must contain 1 to 255 characters.'}, status=status.HTTP_400_BAD_REQUEST)
    if not isinstance(description, str):
        return Response({'detail': 'description must be text.'}, status=status.HTTP_400_BAD_REQUEST)
    if visibility not in DSASheet.Visibility.values:
        return Response({'detail': 'visibility must be private or public.'}, status=status.HTTP_400_BAD_REQUEST)
    sheet.title = title.strip()
    sheet.description = description
    sheet.visibility = visibility
    sheet.save()
    return Response(DSASheetSerializer(sheet, context={'request': request}).data)


@api_view(['DELETE'])
@permission_classes([IsAuthenticated])
def delete_dsasheet(request, slug):
    sheet = _get_owned_dsasheet(request.user, slug)
    if sheet is None:
        return Response({'detail': 'Sheet not found or you do not own it.'}, status=status.HTTP_404_NOT_FOUND)
    sheet.delete()
    return Response(status=status.HTTP_204_NO_CONTENT)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def duplicate_dsasheet(request, slug):
    source = _get_visible_dsasheet(request.user, slug)
    if source is None:
        return Response({'detail': 'Sheet not found.'}, status=status.HTTP_404_NOT_FOUND)
    duplicate = DSASheet.objects.create(
        title=f'{source.title} (copy)',
        description=source.description,
        author='My Sheet',
        source_type=DSASheet.SourceType.USER_UPLOADED,
        owner=request.user,
        visibility=DSASheet.Visibility.PRIVATE,
        total_problems=source.problems.count(),
    )
    DSASheetProblem.objects.bulk_create([
        DSASheetProblem(
            sheet=duplicate,
            problem_id=item.problem_id,
            order=item.order,
            category=item.category,
        )
        for item in source.problems.all()
    ])
    return Response(DSASheetSerializer(duplicate, context={'request': request}).data, status=status.HTTP_201_CREATED)


def _owned_sheet_or_response(user, slug):
    sheet = _get_owned_dsasheet(user, slug)
    if sheet is None:
        return None, Response(
            {'detail': 'Sheet not found or you do not own it.'},
            status=status.HTTP_404_NOT_FOUND,
        )
    return sheet, None


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def add_problems_to_dsasheet(request, slug):
    sheet, error = _owned_sheet_or_response(request.user, slug)
    if error:
        return error
    problem_ids = request.data.get('problem_ids')
    if not isinstance(problem_ids, list) or not problem_ids or any(type(value) is not int for value in problem_ids):
        return Response({'detail': 'problem_ids must be a non-empty list of integer IDs.'}, status=status.HTTP_400_BAD_REQUEST)
    if len(set(problem_ids)) != len(problem_ids):
        return Response({'detail': 'problem_ids cannot contain duplicates.'}, status=status.HTTP_400_BAD_REQUEST)
    problems = list(Problem.objects.filter(id__in=problem_ids))
    if len(problems) != len(problem_ids):
        return Response({'detail': 'One or more problems do not exist.'}, status=status.HTTP_400_BAD_REQUEST)
    existing_ids = set(sheet.problems.values_list('problem_id', flat=True))
    additions = [
        DSASheetProblem(sheet=sheet, problem=problem, order=sheet.total_problems + index)
        for index, problem in enumerate(problems)
        if problem.id not in existing_ids
    ]
    DSASheetProblem.objects.bulk_create(additions)
    sheet.total_problems = sheet.problems.count()
    sheet.save(update_fields=['total_problems', 'updated_at'])
    return Response({'added_count': len(additions), 'already_present_count': len(problem_ids) - len(additions)})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def remove_problems_from_dsasheet(request, slug):
    sheet, error = _owned_sheet_or_response(request.user, slug)
    if error:
        return error
    problem_ids = request.data.get('problem_ids')
    if not isinstance(problem_ids, list) or not problem_ids or any(type(value) is not int for value in problem_ids):
        return Response({'detail': 'problem_ids must be a non-empty list of integer IDs.'}, status=status.HTTP_400_BAD_REQUEST)
    removed_count, _ = sheet.problems.filter(problem_id__in=set(problem_ids)).delete()
    sheet.total_problems = sheet.problems.count()
    sheet.save(update_fields=['total_problems', 'updated_at'])
    return Response({'removed_count': removed_count})


@api_view(['PATCH'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def reorder_dsasheet_problems(request, slug):
    sheet, error = _owned_sheet_or_response(request.user, slug)
    if error:
        return error
    problem_ids = request.data.get('problem_ids')
    if not isinstance(problem_ids, list) or any(type(value) is not int for value in problem_ids):
        return Response({'detail': 'problem_ids must be a list of integer IDs.'}, status=status.HTTP_400_BAD_REQUEST)
    current_ids = set(sheet.problems.values_list('problem_id', flat=True))
    if len(problem_ids) != len(current_ids) or len(set(problem_ids)) != len(problem_ids) or set(problem_ids) != current_ids:
        return Response({'detail': 'Provide every sheet problem exactly once in the new order.'}, status=status.HTTP_400_BAD_REQUEST)
    for order, problem_id in enumerate(problem_ids, start=1):
        sheet.problems.filter(problem_id=problem_id).update(order=order)
    return Response({'reordered_count': len(problem_ids)})


def _normalized_sheet_title(value):
    value = re.sub(r'^\s*\d{1,5}\s*\|\s*', '', value or '')
    return re.sub(r'[^a-z0-9]+', ' ', value.casefold()).strip()


def _problem_slug_from_url(value):
    if not value:
        return None
    parsed = urlparse(value)
    if parsed.scheme not in ('http', 'https') or parsed.hostname not in (
        'leetcode.com',
        'www.leetcode.com',
        'leetcode.cn',
        'www.leetcode.cn',
    ):
        return None
    match = re.match(r'^/problems/([a-z0-9-]+)(?:/description)?/?$', parsed.path, re.I)
    return match.group(1).lower() if match else None


def _is_valid_import_problem_url(value, leetcode_id):
    parsed = urlparse(value or '')
    raw_id = str(leetcode_id or '').strip()
    if parsed.scheme not in ('http', 'https') or parsed.hostname not in (
        'leetcode.com',
        'www.leetcode.com',
        'leetcode.cn',
        'www.leetcode.cn',
    ):
        return False
    if _problem_slug_from_url(value):
        return True
    search_ids = parse_qs(parsed.query).get('search', [])
    return (
        parsed.path.rstrip('/') == '/problemset'
        and raw_id.isdigit()
        and len(search_ids) == 1
        and search_ids[0].isdigit()
        and int(search_ids[0]) == int(raw_id)
    )


def _build_problem_match_index():
    by_id = {}
    by_slug = {}
    by_title = {}
    by_word = {}
    for problem in Problem.objects.only('id', 'title', 'leetcode_id', 'slug', 'difficulty', 'link').iterator():
        by_id[problem.leetcode_id] = problem
        by_slug[problem.slug.casefold()] = problem
        normalized_title = _normalized_sheet_title(problem.title)
        if normalized_title:
            by_title.setdefault(normalized_title, []).append(problem)
            for word in set(normalized_title.split()):
                by_word.setdefault(word, []).append(problem)
    return {'by_id': by_id, 'by_slug': by_slug, 'by_title': by_title, 'by_word': by_word}


def _match_imported_problem(row, catalog):
    raw_id = str(row.get('leetcode_id') or '').strip()
    if raw_id:
        try:
            leetcode_id = int(raw_id)
        except (TypeError, ValueError):
            leetcode_id = 0
        if leetcode_id > 0:
            problem = catalog['by_id'].get(leetcode_id)
            return problem, ('id' if problem else None, [])

    problem = None
    match_type = None
    slug = _problem_slug_from_url(row.get('url') or row.get('link') or '')
    if problem is None and slug:
        problem = catalog['by_slug'].get(slug.casefold())
        if problem:
            match_type = 'url'
    normalized_title = _normalized_sheet_title(row.get('title'))
    if problem is None and normalized_title:
        exact = catalog['by_title'].get(normalized_title, [])
        if len(exact) == 1:
            problem = exact[0]
            match_type = 'title'
    suggestions = []
    if problem is None and normalized_title:
        candidates_by_id = {
            item.id: item
            for word in set(normalized_title.split())
            for item in catalog['by_word'].get(word, [])
        }
        candidates = [
            item for item in candidates_by_id.values()
            if difflib.SequenceMatcher(None, normalized_title, _normalized_sheet_title(item.title)).ratio() >= 0.82
        ]
        suggestions = [
            {
                'id': item.id,
                'title': item.title,
                'leetcode_id': item.leetcode_id,
                'url': item.link,
                'difficulty': item.difficulty,
            }
            for item in sorted(
                candidates,
                key=lambda item: difflib.SequenceMatcher(None, normalized_title, _normalized_sheet_title(item.title)).ratio(),
                reverse=True,
            )[:3]
        ]
    return problem, (match_type, suggestions)


def _preview_import_rows(rows):
    catalog = _build_problem_match_index()
    seen = {}
    output = []
    for index, row in enumerate(rows):
        title = str(row.get('title') or '').strip()
        problem, match_data = _match_imported_problem(row, catalog)
        match_type, suggestions = match_data
        resolved_row = dict(row)
        if problem:
            if not resolved_row.get('leetcode_id'):
                resolved_row['leetcode_id'] = str(problem.leetcode_id)
            if not resolved_row.get('url') and _problem_slug_from_url(problem.link):
                resolved_row['url'] = problem.link
        raw_id = str(resolved_row.get('leetcode_id') or '').strip()
        url = str(resolved_row.get('url') or resolved_row.get('link') or '').strip()
        difficulty = str(resolved_row.get('difficulty') or '').strip().title()
        duplicate_key = f'id:{raw_id}' if raw_id else (
            f'url:{_problem_slug_from_url(url)}' if _problem_slug_from_url(url)
            else f'title:{_normalized_sheet_title(title)}'
        )
        original_id = str(row.get('leetcode_id') or '').strip()
        original_url = str(row.get('url') or row.get('link') or '').strip()
        original_url_slug = _problem_slug_from_url(original_url)
        metadata_conflicts = bool(problem) and match_type != 'id' and (
            (original_id.isdigit() and int(original_id) != problem.leetcode_id)
            or (original_url_slug and original_url_slug != problem.slug)
            or _normalized_sheet_title(title) != _normalized_sheet_title(problem.title)
        )
        validation_errors = []
        if not title:
            validation_errors.append('Problem title is missing.')
        if original_id and (not original_id.isdigit() or int(original_id) < 1):
            validation_errors.append('LeetCode ID must be a positive whole number.')
        if original_url and not _is_valid_import_problem_url(original_url, original_id):
            validation_errors.append('Problem URL must be a LeetCode problem link.')
        original_difficulty = str(row.get('difficulty') or '').strip().title()
        if row.get('difficulty') and original_difficulty not in ('Easy', 'Medium', 'Hard'):
            validation_errors.append('Difficulty must be Easy, Medium, or Hard.')
        invalid = bool(validation_errors)
        missing_fields = []
        if not raw_id:
            missing_fields.append('LeetCode ID')
        if not _is_valid_import_problem_url(url, raw_id):
            missing_fields.append('LeetCode URL')
        missing = not raw_id or not _is_valid_import_problem_url(url, raw_id)
        if invalid:
            status_value = 'invalid'
        elif metadata_conflicts:
            status_value = 'possible_match'
        elif raw_id and duplicate_key in seen:
            status_value = 'same_problem'
        elif duplicate_key in seen:
            status_value = 'duplicate'
        elif problem and not missing:
            status_value = 'already_exists'
        elif suggestions and missing:
            status_value = 'possible_match'
        elif missing:
            status_value = 'missing_metadata'
        else:
            status_value = 'new'
        seen.setdefault(duplicate_key, row)
        output.append({
            **resolved_row,
            'row_number': index + 1,
            'status': status_value,
            'validation_errors': validation_errors,
            'missing_fields': missing_fields,
            'match_type': match_type,
            'existing_problem': (
                {
                    'id': problem.id,
                    'title': problem.title,
                    'leetcode_id': problem.leetcode_id,
                    'url': problem.link,
                    'difficulty': problem.difficulty,
                }
                if problem else None
            ),
            'suggestions': suggestions,
            'selected': status_value not in ('duplicate', 'invalid', 'missing_metadata', 'possible_match'),
            'confirmed_match': False,
        })
    return output


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def preview_dsasheet_import(request):
    upload = request.FILES.get('file')
    if upload is None:
        return Response({'detail': 'Upload a CSV, JSON, PDF, or DOCX file.'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        title, description, parsed_rows = parse_sheet_upload(upload)
    except SheetImportError as error:
        return Response({'detail': str(error)}, status=status.HTTP_400_BAD_REQUEST)
    rows = _preview_import_rows(parsed_rows)
    summary = {
        'total_extracted': len(rows),
        'valid': sum(row['status'] in ('new', 'already_exists', 'same_problem', 'possible_match') for row in rows),
        'matched_existing': sum(row['status'] == 'already_exists' for row in rows),
        'new_problems': sum(row['status'] == 'new' for row in rows),
        'duplicates': sum(row['status'] in ('duplicate', 'same_problem') for row in rows),
        'invalid': sum(row['status'] in ('invalid', 'missing_metadata') for row in rows),
    }
    return Response({'title': title, 'description': description, 'rows': rows, 'summary': summary})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def confirm_dsasheet_import(request):
    title = str(request.data.get('title') or '').strip()
    description = request.data.get('description', '')
    visibility = request.data.get('visibility', DSASheet.Visibility.PRIVATE)
    rows = request.data.get('rows')
    if not title or len(title) > 255 or not isinstance(description, str):
        return Response({'detail': 'Provide a sheet title up to 255 characters and a text description.'}, status=status.HTTP_400_BAD_REQUEST)
    if visibility not in DSASheet.Visibility.values:
        return Response({'detail': 'visibility must be private or public.'}, status=status.HTTP_400_BAD_REQUEST)
    if not isinstance(rows, list) or len(rows) > MAX_SHEET_ROWS:
        return Response({'detail': f'rows must be a list of at most {MAX_SHEET_ROWS} entries.'}, status=status.HTTP_400_BAD_REQUEST)
    if any(not isinstance(row, dict) or type(row.get('selected')) is not bool for row in rows):
        return Response({'detail': 'Each import row must include a boolean selected value.'}, status=status.HTTP_400_BAD_REQUEST)
    selected_rows = [row for row in rows if row['selected']]
    if not selected_rows:
        return Response({'detail': 'Select at least one valid problem to import.'}, status=status.HTTP_400_BAD_REQUEST)

    prepared_rows = []
    prepared_by_leetcode_id = {}
    seen_problem_ids = {}
    for row in selected_rows:
        name = str(row.get('title') or '').strip()
        raw_id = str(row.get('leetcode_id') or '').strip()
        url = str(row.get('url') or row.get('link') or '').strip()
        difficulty = str(row.get('difficulty') or '').strip().title()
        if (
            not name
            or len(name) > 255
            or not raw_id.isdigit()
            or int(raw_id) < 1
            or (difficulty and difficulty not in ('Easy', 'Medium', 'Hard'))
        ):
            return Response({'detail': f'Row {row.get("row_number", "?")} needs a title and valid LeetCode ID; difficulty may be left blank.'}, status=status.HTTP_400_BAD_REQUEST)
        leetcode_id = int(raw_id)
        if len(url) > 2000 or not _is_valid_import_problem_url(url, leetcode_id):
            return Response({'detail': f'Row {row.get("row_number", "?")} needs a valid LeetCode problem URL.'}, status=status.HTTP_400_BAD_REQUEST)
        id_match = Problem.objects.filter(leetcode_id=leetcode_id).first()
        candidates = {id_match.pk: id_match} if id_match else {}
        explicit_match_id = row.get('matched_problem_id')
        matched = None
        if explicit_match_id:
            try:
                confirmed = Problem.objects.get(pk=int(explicit_match_id))
            except (TypeError, ValueError, Problem.DoesNotExist):
                return Response({'detail': f'Row {row.get("row_number", "?")} selected a problem that no longer exists.'}, status=status.HTTP_400_BAD_REQUEST)
            if confirmed.pk not in candidates and not row.get('confirmed_match'):
                return Response({'detail': f'Row {row.get("row_number", "?")} requires explicit confirmation for this possible match.'}, status=status.HTTP_400_BAD_REQUEST)
            matched = confirmed
        elif len(candidates) > 1:
            return Response({'detail': f'Row {row.get("row_number", "?")} identifiers point to different catalog problems. Choose and confirm the correct match.'}, status=status.HTTP_400_BAD_REQUEST)
        elif candidates:
            matched = next(iter(candidates.values()))

        if matched:
            metadata_conflicts = matched.leetcode_id != leetcode_id
            if metadata_conflicts and (
                not row.get('confirmed_match')
                or str(explicit_match_id) != str(matched.id)
            ):
                return Response({'detail': f'Row {row.get("row_number", "?")} has conflicting catalog metadata. Choose and confirm the exact existing problem, or edit the row.'}, status=status.HTTP_400_BAD_REQUEST)
        elif row.get('status') == 'possible_match':
            return Response({'detail': f'Confirm the suggested problem match for row {row.get("row_number", "?")}, or deselect it.'}, status=status.HTTP_400_BAD_REQUEST)

        patterns = row.get('patterns', [])
        if not isinstance(patterns, list) or len(patterns) > 20 or any(
            not isinstance(pattern, str) or not pattern.strip() or len(pattern.strip()) > 100
            for pattern in patterns
        ):
            return Response({'detail': f'Row {row.get("row_number", "?")} has invalid pattern names.'}, status=status.HTTP_400_BAD_REQUEST)
        category = row.get('category', '')
        if not isinstance(category, str) or len(category) > 255:
            return Response({'detail': f'Row {row.get("row_number", "?")} has an invalid category.'}, status=status.HTTP_400_BAD_REQUEST)
        problem_description = row.get('description', '')
        if not isinstance(problem_description, str) or len(problem_description) > 50000:
            return Response({'detail': f'Row {row.get("row_number", "?")} has an invalid problem description.'}, status=status.HTTP_400_BAD_REQUEST)
        if not patterns and category.strip():
            patterns = [category.strip()]
        prior = prepared_by_leetcode_id.get(leetcode_id)
        row_slug = _problem_slug_from_url(url)
        if prior:
            prior_slug = _problem_slug_from_url(prior['url'])
            if (
                (prior_slug and row_slug and prior_slug != row_slug)
                or (
                    prior['difficulty']
                    and difficulty
                    and prior['difficulty'] != difficulty
                )
                or (
                    prior['existing_problem']
                    and matched
                    and prior['existing_problem'].id != matched.id
                )
            ):
                return Response({'detail': f'Row {row.get("row_number", "?")} conflicts with another row for LeetCode #{leetcode_id}.'}, status=status.HTTP_400_BAD_REQUEST)
            for pattern in patterns:
                if pattern not in prior['patterns']:
                    prior['patterns'].append(pattern)
            row_categories = [category] if category else patterns
            for row_category in row_categories:
                if row_category not in prior['categories']:
                    prior['categories'].append(row_category)
            prior['category'] = ', '.join(prior['categories'])
            if len(prior['category']) > 255:
                return Response({'detail': f'Rows for LeetCode #{leetcode_id} have too many category labels.'}, status=status.HTTP_400_BAD_REQUEST)
            if not prior['difficulty']:
                prior['difficulty'] = difficulty
            if not prior['description']:
                prior['description'] = problem_description
            continue
        if matched and matched.id in seen_problem_ids:
            return Response({'detail': f'Row {row.get("row_number", "?")} duplicates another selected catalog problem.'}, status=status.HTTP_400_BAD_REQUEST)
        if matched:
            seen_problem_ids[matched.id] = leetcode_id
        categories = [category] if category else list(dict.fromkeys(patterns))
        prepared_rows.append({
            'row': row,
            'title': name,
            'leetcode_id': leetcode_id,
            'url': url,
            'difficulty': difficulty,
            'description': problem_description,
            'existing_problem': matched,
            'patterns': patterns,
            'categories': categories,
            'category': ', '.join(categories),
        })
        prepared_by_leetcode_id[leetcode_id] = prepared_rows[-1]

    with transaction.atomic():
        sheet = DSASheet.objects.create(
            title=title,
            description=description,
            author='My Sheet',
            source_type=DSASheet.SourceType.USER_UPLOADED,
            owner=request.user,
            visibility=visibility,
        )
        added_problem_ids = set()
        matched_count = 0
        imported_count = 0
        for prepared in prepared_rows:
            row = prepared['row']
            problem = prepared['existing_problem']
            if problem is None:
                problem = Problem.objects.create(
                    title=prepared['title'],
                    leetcode_id=prepared['leetcode_id'],
                    link=prepared['url'],
                    difficulty=prepared['difficulty'],
                    description=prepared['description'],
                )
                imported_count += 1
            else:
                matched_count += 1
                if prepared['description'] and not problem.description:
                    problem.description = prepared['description']
                    problem.save(update_fields=['description'])
            pattern_records = []
            for pattern_name in prepared['patterns']:
                pattern = Pattern.objects.filter(p_name__iexact=pattern_name).first()
                if pattern is None:
                    pattern = Pattern.objects.create(p_name=pattern_name)
                pattern_records.append(pattern)
            if pattern_records:
                problem.patterns.add(*pattern_records)
            if problem.id in added_problem_ids:
                continue
            added_problem_ids.add(problem.id)
            DSASheetProblem.objects.create(
                sheet=sheet,
                problem=problem,
                order=len(added_problem_ids),
                category=prepared['category'],
            )

        sheet.total_problems = len(added_problem_ids)
        sheet.save(update_fields=['total_problems', 'updated_at'])

    return Response({
        'sheet': DSASheetSerializer(sheet, context={'request': request}).data,
        'summary': {
            'total_extracted': len(rows),
            'imported_rows': len(added_problem_ids),
            'source_rows_imported': len(selected_rows),
            'merged_pattern_rows': len(selected_rows) - len(prepared_rows),
            'matched_existing': matched_count,
            'new_problems_created': imported_count,
            'duplicates_skipped': sum(row.get('status') == 'duplicate' for row in rows),
            'invalid_rows': sum(row.get('status') in ('invalid', 'missing_metadata') for row in rows),
        },
    }, status=status.HTTP_201_CREATED)


@api_view(['POST'])
@permission_classes([AllowAny])
def register(request):
    serializer = RegisterSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    user = serializer.save()
    refresh = RefreshToken.for_user(user)
    return Response({
        'user': UserSerializer(user).data,
        'access': str(refresh.access_token),
        'refresh': str(refresh),
    }, status=status.HTTP_201_CREATED)


@api_view(['POST'])
@permission_classes([AllowAny])
def login(request):
    username = request.data.get('username')
    password = request.data.get('password')
    user = authenticate(request, username=username, password=password)

    if user is None:
        return Response(
            {'detail': 'Invalid username or password.'},
            status=status.HTTP_401_UNAUTHORIZED,
        )

    refresh = RefreshToken.for_user(user)
    return Response({
        'user': UserSerializer(user).data,
        'access': str(refresh.access_token),
        'refresh': str(refresh),
    })


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def current_user(request):
    return Response(UserSerializer(request.user).data)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def profile(request):
    solved_problems = UserProblem.objects.filter(
        user=request.user,
        solved=True,
    ).select_related('problem__pattern').order_by('-last_reviewed')
    return Response({
        'user': UserSerializer(request.user).data,
        'solved_problems': UserProblemSerializer(solved_problems, many=True).data,
    })


@api_view(['GET', 'PUT'])
@permission_classes([IsAuthenticated])
def user_profile(request):
    if request.method == 'PUT':
        serializer = UserProfileSerializer(request.user, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)

    return Response({
        **UserProfileSerializer(request.user).data,
        'stats': {
            'problems_solved': UserProblem.objects.filter(user=request.user, solved=True).count(),
            'problems_tracked': UserProblemProgress.objects.filter(user=request.user, is_tracked=True).count(),
            'assessments_completed': Assessment.objects.filter(user=request.user, status='completed').count(),
        },
    })


@api_view(['GET', 'PUT'])
@permission_classes([IsAuthenticated])
def user_settings(request):
    settings_record, _ = UserSettings.objects.get_or_create(user=request.user)
    if request.method == 'PUT':
        if 'leetcode_username' in request.data:
            return Response(
                {'leetcode_username': ['Use the LeetCode connection endpoint to validate and connect an account.']},
                status=status.HTTP_400_BAD_REQUEST,
            )
        serializer = UserSettingsSerializer(settings_record, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)
    return Response(UserSettingsSerializer(settings_record).data)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def change_password(request):
    serializer = ChangePasswordSerializer(data=request.data, context={'request': request})
    serializer.is_valid(raise_exception=True)
    if not check_password(serializer.validated_data['current_password'], request.user.password):
        return Response({'current_password': ['Current password is incorrect.']}, status=status.HTTP_400_BAD_REQUEST)
    request.user.set_password(serializer.validated_data['new_password'])
    request.user.save(update_fields=['password'])
    return Response({'detail': 'Password changed successfully.'})


@api_view(['DELETE'])
@permission_classes([IsAuthenticated])
def delete_account(request):
    password = request.data.get('password')
    if not isinstance(password, str) or not check_password(password, request.user.password):
        return Response({'password': ['Password is incorrect.']}, status=status.HTTP_400_BAD_REQUEST)
    request.user.delete()
    return Response(status=status.HTTP_204_NO_CONTENT)


def _leetcode_status(user):
    settings_record, _ = UserSettings.objects.get_or_create(user=user)
    problems = LeetCodeSyncedProblem.objects.filter(user=user).select_related('problem')
    return {
        'connected': bool(settings_record.leetcode_username),
        'username': settings_record.leetcode_username or None,
        'profile_url': (
            f'https://leetcode.com/u/{settings_record.leetcode_username}/'
            if settings_record.leetcode_username else None
        ),
        'last_synced_at': settings_record.leetcode_last_synced_at,
        'problems': [
            {
                'id': entry.problem_id,
                'title': entry.problem.title,
                'title_slug': entry.title_slug,
                'url': f'https://leetcode.com/problems/{entry.title_slug}/',
                'difficulty': entry.problem.difficulty,
                'accepted_at': entry.accepted_at,
            }
            for entry in problems
        ],
    }


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def leetcode_status(request):
    return Response(_leetcode_status(request.user))


def _acquire_leetcode_sync_lock(user, automatic, force=False):
    now = timezone.now()
    settings_record, _ = UserSettings.objects.get_or_create(user=user)
    if automatic and not force and settings_record.leetcode_last_synced_at:
        if settings_record.leetcode_last_synced_at > now - timedelta(minutes=15):
            return settings_record, None, 'Synchronization is not due yet.'
    if (
        automatic
        and not force
        and settings_record.leetcode_last_sync_attempt_at
        and settings_record.leetcode_last_sync_attempt_at > now - timedelta(minutes=1)
    ):
        return settings_record, None, 'A recent synchronization attempt is still within its retry cooldown.'

    if settings_record.leetcode_sync_lock_until and settings_record.leetcode_sync_lock_until > now:
        if automatic:
            return settings_record, None, 'A synchronization is already in progress.'
        raise LeetCodeError('A LeetCode synchronization is already in progress.', 429)

    if (
        not automatic
        and not force
        and settings_record.leetcode_last_sync_attempt_at
        and settings_record.leetcode_last_sync_attempt_at > now - timedelta(seconds=15)
    ):
        raise LeetCodeError('Please wait a few seconds before syncing again.', 429)

    token = str(uuid4())
    claimed = UserSettings.objects.filter(pk=settings_record.pk).filter(
        Q(leetcode_sync_lock_until__isnull=True)
        | Q(leetcode_sync_lock_until__lte=now)
    ).update(
        leetcode_sync_lock_token=token,
        leetcode_sync_lock_until=now + timedelta(minutes=3),
        leetcode_last_sync_attempt_at=now,
    )
    if not claimed:
        if automatic:
            return settings_record, None, 'A synchronization is already in progress.'
        raise LeetCodeError('A LeetCode synchronization is already in progress.', 429)
    return settings_record, token, None


def _synchronize_leetcode(user, automatic=False, force=False):
    settings_record, _ = UserSettings.objects.get_or_create(user=user)
    if not settings_record.leetcode_username:
        if automatic:
            return Response({
                'success': True,
                'skipped': True,
                'message': 'No LeetCode account is connected.',
                'problems': [],
            })
        return Response({'detail': 'Connect a LeetCode account before syncing.'}, status=status.HTTP_400_BAD_REQUEST)

    try:
        settings_record, lock_token, skip_reason = _acquire_leetcode_sync_lock(
            user,
            automatic=automatic,
            force=force,
        )
        if skip_reason:
            return Response({
                'success': True,
                'skipped': True,
                'username': settings_record.leetcode_username,
                'last_synced_at': settings_record.leetcode_last_synced_at,
                'message': skip_reason,
                'problems': [],
            })
    except LeetCodeError as error:
        return Response({'detail': str(error)}, status=error.status_code)

    try:
        result = sync_recent_problems(
            user,
            settings_record.leetcode_username,
            lock_token=lock_token,
        )
        result['imported_count'] = result['added']
        return Response(result)
    except LeetCodeError as error:
        return Response({'detail': str(error)}, status=error.status_code)
    except (OSError, ValueError) as error:
        return Response({'detail': str(error)}, status=status.HTTP_502_BAD_GATEWAY)
    finally:
        UserSettings.objects.filter(
            pk=settings_record.pk,
            leetcode_sync_lock_token=lock_token,
        ).update(leetcode_sync_lock_token='', leetcode_sync_lock_until=None)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def connect_leetcode(request):
    value = request.data.get('username', request.data.get('profile_url'))
    try:
        username = normalize_leetcode_username(value)
        username = validate_public_profile(username)
    except ValueError as error:
        return Response({'username': [str(error)]}, status=status.HTTP_400_BAD_REQUEST)
    except LeetCodeError as error:
        return Response({'detail': str(error)}, status=error.status_code)

    settings_record, _ = UserSettings.objects.get_or_create(user=request.user)
    changed_connection = settings_record.leetcode_username != username
    if changed_connection:
        settings_record.leetcode_username = username
        settings_record.leetcode_last_synced_at = None
        settings_record.save(update_fields=['leetcode_username', 'leetcode_last_synced_at'])
        LeetCodeSyncedProblem.objects.filter(user=request.user).delete()
    return _synchronize_leetcode(request.user, force=changed_connection)


@api_view(['DELETE', 'POST'])
@permission_classes([IsAuthenticated])
def disconnect_leetcode(request):
    settings_record, _ = UserSettings.objects.get_or_create(user=request.user)
    settings_record.leetcode_username = ''
    settings_record.leetcode_last_synced_at = None
    settings_record.leetcode_sync_lock_token = ''
    settings_record.leetcode_sync_lock_until = None
    settings_record.save(update_fields=[
        'leetcode_username',
        'leetcode_last_synced_at',
        'leetcode_sync_lock_token',
        'leetcode_sync_lock_until',
    ])
    if request.method == 'DELETE':
        return Response(status=status.HTTP_204_NO_CONTENT)
    return Response(UserSettingsSerializer(settings_record).data)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def sync_leetcode(request):
    automatic = request.data.get('automatic', False)
    if not isinstance(automatic, bool):
        return Response({'automatic': ['Must be a boolean.']}, status=status.HTTP_400_BAD_REQUEST)
    return _synchronize_leetcode(request.user, automatic=automatic)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def submit_review(request):
    """Submit an SM-2 review and update the user's per-problem progress."""
    problem_id = request.data.get('problem_id')
    confidence = request.data.get('confidence_rating')
    if confidence is None:
        confidence = request.data.get('confidence')

    if problem_id is None or confidence is None:
        return Response({'detail': 'problem_id and confidence_rating are required.'}, status=status.HTTP_400_BAD_REQUEST)

    try:
        confidence = int(confidence)
    except (TypeError, ValueError):
        return Response({'detail': 'confidence_rating must be an integer between 1 and 5.'}, status=status.HTTP_400_BAD_REQUEST)

    if confidence < 1 or confidence > 5:
        return Response({'detail': 'confidence_rating must be between 1 and 5.'}, status=status.HTTP_400_BAD_REQUEST)

    try:
        problem = Problem.objects.select_related('pattern').get(id=problem_id)
    except Problem.DoesNotExist:
        return Response({'detail': 'Problem not found.'}, status=status.HTTP_404_NOT_FOUND)

    progress, _ = UserProblemProgress.objects.get_or_create(
        user=request.user,
        problem=problem,
        defaults={'is_tracked': True, 'easiness_factor': 2.5, 'interval': 0, 'repetition_number': 0},
    )

    current_interval = progress.interval or 0
    current_rep_number = progress.repetition_number or 0
    current_ef = progress.easiness_factor or 2.5
    next_state = calculate_next_review(
        confidence=confidence,
        difficulty=problem.difficulty,
        ef=current_ef,
        interval=current_interval,
        rep_number=current_rep_number,
    )

    progress.easiness_factor = next_state['easiness_factor']
    progress.interval = next_state['interval']
    progress.repetition_number = next_state['repetition_number']
    progress.confidence_rating = confidence
    progress.last_reviewed_at = timezone.now()
    progress.next_review_date = timezone.now() + timedelta(days=next_state['interval'])
    progress.is_tracked = True
    progress.updated_at = timezone.now()
    progress.save()

    solved_progress, _ = UserProblem.objects.get_or_create(
        user=request.user,
        problem=problem,
    )
    scheduled_for = solved_progress.next_revision if solved_progress.revision_count else None
    solved_progress.solved = True
    solved_progress.confidence = confidence
    solved_progress.interval = next_state['interval']
    solved_progress.last_reviewed = progress.last_reviewed_at
    solved_progress.next_revision = progress.next_review_date
    solved_progress.revision_count += 1
    solved_progress.save()
    ReviewEvent.objects.create(
        user=request.user,
        problem=problem,
        confidence=confidence,
        scheduled_for=scheduled_for,
        reviewed_at=progress.last_reviewed_at,
    )
    generate_milestone_assessments(request.user)

    return Response({
        'problem_id': problem.id,
        'confidence_rating': confidence,
        'next_review_date': progress.next_review_date,
        'interval': progress.interval,
        'repetition_number': progress.repetition_number,
        'easiness_factor': progress.easiness_factor,
    }, status=status.HTTP_200_OK)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def due_today(request):
    today = timezone.now().date()
    items = UserProblemProgress.objects.filter(
        user=request.user,
        is_tracked=True,
        next_review_date__date__lte=today,
    ).select_related('problem__pattern').order_by('next_review_date')

    payload = []
    for item in items:
        overdue_days = max(0, (today - item.next_review_date.date()).days) if item.next_review_date else 0
        payload.append({
            'id': item.id,
            'problem': ProblemSerializer(item.problem).data,
            'confidence_rating': item.confidence_rating,
            'interval': item.interval,
            'repetition_number': item.repetition_number,
            'easiness_factor': item.easiness_factor,
            'next_review_date': item.next_review_date,
            'overdue_days': overdue_days,
        })

    payload.sort(key=lambda item: (-int(item['overdue_days']), item['next_review_date'] or timezone.now()))
    return Response(payload)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def today_revisions(request):
    now = timezone.now()
    due_items = UserProblem.objects.filter(
        user=request.user,
        solved=True,
        next_revision__lte=now,
    ).select_related('problem__pattern').order_by('next_revision')
    return Response(UserProblemSerializer(due_items, many=True).data)


def _review_streaks(review_dates, today):
    ordered_dates = sorted(set(review_dates))
    if not ordered_dates:
        return 0, 0

    longest = current_run = 1
    for previous, current in zip(ordered_dates, ordered_dates[1:]):
        if (current - previous).days <= 2:
            current_run += 1
        else:
            current_run = 1
        longest = max(longest, current_run)

    current_streak = 0
    if (today - ordered_dates[-1]).days <= 2:
        current_streak = 1
        for previous, current in zip(reversed(ordered_dates[:-1]), reversed(ordered_dates[1:])):
            if (current - previous).days > 2:
                break
            current_streak += 1

    return current_streak, longest


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def dashboard_stats(request):
    user = request.user
    now = timezone.now()
    today = timezone.localdate(now)
    week_start_date = today - timedelta(days=today.weekday())
    week_end_date = week_start_date + timedelta(days=7)
    review_window_start = timezone.make_aware(
        datetime.combine(today - timedelta(days=6), time.min),
        timezone.get_current_timezone(),
    )
    review_window_end = timezone.make_aware(
        datetime.combine(today + timedelta(days=1), time.min),
        timezone.get_current_timezone(),
    )
    week_start = timezone.make_aware(
        datetime.combine(week_start_date, time.min),
        timezone.get_current_timezone(),
    )
    week_end = timezone.make_aware(
        datetime.combine(week_end_date, time.min),
        timezone.get_current_timezone(),
    )

    tracked = UserProblemProgress.objects.filter(user=user, is_tracked=True)
    tracked_metrics = tracked.aggregate(
        total=Count('id'),
        due_today=Count('id', filter=Q(next_review_date__date__lte=today)),
        due_this_week=Count('id', filter=Q(next_review_date__date__lt=week_end_date)),
        patterns=Count(
            'problem__pattern_id',
            filter=Q(problem__pattern_id__isnull=False),
            distinct=True,
        ),
        next_review=Min('next_review_date', filter=Q(next_review_date__gt=now)),
    )
    review_events = ReviewEvent.objects.filter(user=user)
    review_metrics = review_events.aggregate(
        total=Count('id'),
        average=Avg('confidence'),
        this_week=Count('id', filter=Q(
            reviewed_at__gte=week_start,
            reviewed_at__lt=now,
        )),
    )
    reviews_done = review_metrics['total']
    completed_due_reviews = review_events.filter(
        scheduled_for__gte=review_window_start,
        scheduled_for__lte=now,
    ).count()
    outstanding_reviews = tracked.filter(
        next_review_date__gte=review_window_start,
        next_review_date__lte=now,
    ).count()
    reviews_due = completed_due_reviews + outstanding_reviews

    activity_start_date = today - timedelta(days=89)
    activity_start = timezone.make_aware(
        datetime.combine(activity_start_date, time.min),
        timezone.get_current_timezone(),
    )
    activity = {
        row['review_day']: row['count']
        for row in review_events.filter(
            reviewed_at__gte=activity_start,
            reviewed_at__lt=review_window_end,
        ).annotate(
            review_day=TruncDate('reviewed_at'),
        ).values('review_day').annotate(
            count=Count('id'),
        )
    }
    activity_last_90days = [
        {
            'date': activity_start_date + timedelta(days=offset),
            'count': activity.get(activity_start_date + timedelta(days=offset), 0),
        }
        for offset in range(90)
    ]
    review_dates = review_events.annotate(
        review_day=TruncDate('reviewed_at'),
    ).values_list('review_day', flat=True).distinct()
    current_streak, longest_streak = _review_streaks(review_dates, today)

    tracked_count = tracked_metrics['total']
    sheets_in_progress = DSASheet.objects.annotate(
        sheet_problem_count=Count('problems', distinct=True),
        sheet_tracked_count=Count(
            'problems',
            filter=Q(
                problems__problem__sm2_progress__user=user,
                problems__problem__sm2_progress__is_tracked=True,
            ),
            distinct=True,
        ),
    ).filter(
        sheet_tracked_count__gt=0,
    ).exclude(
        sheet_tracked_count=F('sheet_problem_count'),
    ).count()
    this_week_solved = UserProblem.objects.filter(
        user=user,
        solved=True,
        created_at__gte=week_start,
        created_at__lt=week_end,
    ).count()

    return Response({
        'total_problems_tracked': tracked_count,
        'problems_due_today': tracked_metrics['due_today'],
        'problems_due_this_week': tracked_metrics['due_this_week'],
        'current_streak': current_streak,
        'longest_streak': longest_streak,
        'revision_completion_7days': round(completed_due_reviews * 100 / reviews_due) if reviews_due else 0,
        'total_reviews_done': reviews_done,
        'avg_confidence': round(review_metrics['average'], 2) if review_metrics['average'] is not None else None,
        'patterns_covered': tracked_metrics['patterns'],
        'sheets_in_progress': sheets_in_progress,
        'this_week_solved': this_week_solved,
        'this_week_reviewed': review_metrics['this_week'],
        'activity_last_90days': activity_last_90days,
        'has_leetcode_connected': UserProblem.objects.filter(user=user, source='import').exists(),
        'onboarding_status': 'new' if tracked_count == 0 else 'active' if reviews_done else 'exploring',
        'next_review_date': tracked_metrics['next_review'],
    })


def _assessment_source_problems(user, source_type, pattern_ids, sheet_slug, problem_ids):
    sheet = None
    queryset = Problem.objects.all()
    if source_type == 'patterns':
        if not isinstance(pattern_ids, list) or not pattern_ids or any(type(value) is not int for value in pattern_ids):
            return None, None, Response({'detail': 'Select at least one valid pattern.'}, status=status.HTTP_400_BAD_REQUEST)
        selected_patterns = list(Pattern.objects.filter(id__in=set(pattern_ids)))
        if len(selected_patterns) != len(set(pattern_ids)):
            return None, None, Response({'detail': 'One or more selected patterns do not exist.'}, status=status.HTTP_400_BAD_REQUEST)
        pattern_filter = Q(pattern_id__in=pattern_ids) | Q(patterns__id__in=pattern_ids)
        for pattern in selected_patterns:
            name = pattern.p_name.strip()
            category_filter = (
                Q(sheets__category__iexact=name)
                | Q(sheets__category__istartswith=f'{name},')
                | Q(sheets__category__iendswith=f', {name}')
                | Q(sheets__category__iendswith=f',{name}')
                | Q(sheets__category__icontains=f', {name},')
                | Q(sheets__category__icontains=f',{name},')
            )
            pattern_filter |= Q(pattern_id__isnull=True, patterns__isnull=True) & category_filter
        queryset = queryset.filter(pattern_filter).distinct()
    elif source_type == 'sheet':
        sheet = _get_visible_dsasheet(user, sheet_slug)
        if sheet is None:
            return None, None, Response({'detail': 'Select a sheet you can access.'}, status=status.HTTP_400_BAD_REQUEST)
        queryset = queryset.filter(sheets__sheet=sheet)
        if problem_ids:
            if not isinstance(problem_ids, list) or any(type(value) is not int for value in problem_ids):
                return None, None, Response({'detail': 'selected_problem_ids must contain problem IDs.'}, status=status.HTTP_400_BAD_REQUEST)
            sheet_problem_ids = set(sheet.problems.values_list('problem_id', flat=True))
            if not set(problem_ids).issubset(sheet_problem_ids):
                return None, None, Response({'detail': 'Selected questions must belong to the chosen sheet.'}, status=status.HTTP_400_BAD_REQUEST)
            queryset = queryset.filter(id__in=set(problem_ids))
    elif source_type == 'problem_set':
        queryset = queryset.filter(sm2_progress__user=user, sm2_progress__is_tracked=True)
    elif source_type == 'custom':
        if not isinstance(problem_ids, list) or not problem_ids or any(type(value) is not int for value in problem_ids):
            return None, None, Response({'detail': 'Select at least one valid problem.'}, status=status.HTTP_400_BAD_REQUEST)
        unique_ids = set(problem_ids)
        if Problem.objects.filter(id__in=unique_ids).count() != len(unique_ids):
            return None, None, Response({'detail': 'One or more selected problems do not exist.'}, status=status.HTTP_400_BAD_REQUEST)
        queryset = queryset.filter(id__in=unique_ids)
    elif source_type != 'all':
        return None, None, Response({'detail': 'source_type must be all, patterns, sheet, problem_set, or custom.'}, status=status.HTTP_400_BAD_REQUEST)
    return queryset.distinct(), sheet, None


def _assessment_filtered_problems(
    pattern_ids,
    difficulty,
    include_solved,
    avoid_attempted,
    user,
    base_queryset=None,
):
    queryset = base_queryset if base_queryset is not None else Problem.objects.all()
    if base_queryset is None and pattern_ids:
        queryset = queryset.filter(Q(pattern_id__in=pattern_ids) | Q(patterns__id__in=pattern_ids)).distinct()
    if difficulty != 'Mixed':
        queryset = queryset.filter(difficulty=difficulty)
    if not include_solved:
        solved = UserProblem.objects.filter(user=user, solved=True, problem_id=OuterRef('pk'))
        queryset = queryset.annotate(is_solved=Exists(solved)).filter(is_solved=False)
    if avoid_attempted:
        queryset = queryset.exclude(code_submissions__user=user)
    return queryset


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def assessment_preview(request):
    pattern_ids = request.data.get('pattern_ids', [])
    source_type = request.data.get('source_type', 'patterns')
    source_queryset, sheet, error = _assessment_source_problems(
        request.user,
        source_type,
        pattern_ids,
        request.data.get('sheet_slug'),
        request.data.get('selected_problem_ids'),
    )
    if error:
        return error
    pattern_ids = pattern_ids if source_type == 'patterns' else []
    difficulty = request.data.get('difficulty', 'Mixed')
    if difficulty not in ('Easy', 'Medium', 'Hard', 'Mixed'):
        return Response({'detail': 'Invalid difficulty.'}, status=status.HTTP_400_BAD_REQUEST)
    include_solved = bool(request.data.get('include_solved', False))
    avoid_attempted = bool(request.data.get('avoid_attempted', True))
    available = _assessment_filtered_problems(
        pattern_ids, difficulty, include_solved, avoid_attempted, request.user, source_queryset
    ).count()
    full_source_candidates = _assessment_filtered_problems(
        pattern_ids, 'Mixed', include_solved, avoid_attempted, request.user, source_queryset
    )
    by_difficulty = dict(
        full_source_candidates
        .values('difficulty').annotate(count=Count('id')).values_list('difficulty', 'count')
    )
    result = {'available': available, 'difficulty_breakdown': by_difficulty}
    if sheet:
        sheet_problem_ids = list(sheet.problems.values_list('problem_id', flat=True))
        tracked_ids = set(UserProblemProgress.objects.filter(
            user=request.user,
            problem_id__in=sheet_problem_ids,
            is_tracked=True,
        ).values_list('problem_id', flat=True))
        result['sheet'] = {
            'id': sheet.id,
            'title': sheet.title,
            'total_problems': len(sheet_problem_ids),
            'selected_problems': len(set(request.data.get('selected_problem_ids') or sheet_problem_ids)),
            'tracked_count': len(tracked_ids),
            'untracked_count': len(sheet_problem_ids) - len(tracked_ids),
        }
    return Response(result)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def create_assessment(request):
    pattern_ids = request.data.get('pattern_ids', [])
    source_type = request.data.get('source_type', 'patterns')
    source_queryset, sheet, error = _assessment_source_problems(
        request.user,
        source_type,
        pattern_ids,
        request.data.get('sheet_slug'),
        request.data.get('selected_problem_ids'),
    )
    if error:
        return error
    pattern_ids = pattern_ids if source_type == 'patterns' else []

    difficulty = request.data.get('difficulty', 'Mixed')
    question_count = request.data.get('question_count', 5)
    duration = request.data.get('duration_minutes')
    if difficulty not in ('Easy', 'Medium', 'Hard', 'Mixed'):
        return Response({'detail': 'Invalid difficulty.'}, status=status.HTTP_400_BAD_REQUEST)
    if type(question_count) is not int or question_count not in (5, 10, 15, 20):
        return Response({'detail': 'Question count must be 5, 10, 15, or 20.'}, status=status.HTTP_400_BAD_REQUEST)
    if duration not in (30, 45, 60, 90, None):
        return Response({'detail': 'Invalid test duration.'}, status=status.HTTP_400_BAD_REQUEST)

    include_solved = bool(request.data.get('include_solved', False))
    avoid_attempted = bool(request.data.get('avoid_attempted', True))
    randomize = bool(request.data.get('randomize', True))
    candidates = list(_assessment_filtered_problems(
        pattern_ids, difficulty, include_solved, avoid_attempted, request.user, source_queryset
    ))
    if source_type == 'sheet' and not randomize:
        order = dict(sheet.problems.values_list('problem_id', 'order'))
        candidates.sort(key=lambda problem: order.get(problem.id, 0))
    else:
        candidates.sort(key=lambda problem: problem.id)

    if difficulty == 'Mixed':
        buckets = {}
        for problem in candidates:
            buckets.setdefault(problem.difficulty, []).append(problem)
        selected = []
        levels = ['Easy', 'Medium', 'Hard', '']
        index = 0
        while len(selected) < question_count:
            available_bucket = False
            for level in levels:
                bucket = buckets.get(level, [])
                if bucket and index < len(bucket):
                    selected.append(bucket[index])
                    available_bucket = True
                    if len(selected) == question_count:
                        break
            if not available_bucket:
                break
            index += 1
    else:
        selected = candidates

    if len(selected) < question_count:
        return Response({
            'detail': f'Only {len(selected)} questions are available for these filters.',
            'available': len(selected),
        }, status=status.HTTP_400_BAD_REQUEST)
    if randomize:
        import random
        random.shuffle(selected)
    else:
        selected = sorted(selected, key=lambda problem: problem.id)
    selected = selected[:question_count]

    assessment = Assessment.objects.create(
        user=request.user,
        time_limit_minutes=duration or 0,
        total_problems=question_count,
        selected_patterns=pattern_ids,
        difficulty=difficulty,
        source_sheet=sheet,
        configuration={
            'source_type': source_type,
            'source_sheet_slug': sheet.slug if sheet else None,
            'source_sheet_title': sheet.title if sheet else None,
            'selected_problem_ids': [problem.id for problem in selected],
            'include_solved': include_solved,
            'avoid_attempted': avoid_attempted,
            'randomize': randomize,
        },
    )
    AssessmentProblem.objects.bulk_create([
        AssessmentProblem(
            assessment=assessment,
            problem=problem,
            display_order=index,
            status='not_visited',
            draft_code=problem.starter_code or '',
        )
        for index, problem in enumerate(selected, start=1)
    ])
    assessment = Assessment.objects.prefetch_related(
        'problems__problem__pattern', 'problems__problem__patterns'
    ).get(pk=assessment.pk)
    return Response(AssessmentSerializer(assessment).data, status=status.HTTP_201_CREATED)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def assessment_detail(request, assessment_id):
    assessment = Assessment.objects.filter(pk=assessment_id, user=request.user).prefetch_related(
        'problems__problem__pattern', 'problems__problem__patterns'
    ).first()
    if assessment is None:
        return Response({'detail': 'Assessment not found.'}, status=status.HTTP_404_NOT_FOUND)
    if assessment.status == 'in_progress' and assessment.deadline and timezone.now() >= assessment.deadline:
        assessment.status = 'completed'
        assessment.completed_at = timezone.now()
        assessment.save(update_fields=['status', 'completed_at'])
    return Response(AssessmentSerializer(assessment).data)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def save_assessment_draft(request, assessment_id):
    assessment = Assessment.objects.filter(pk=assessment_id, user=request.user).first()
    if not assessment or assessment.status != 'in_progress':
        return Response({'detail': 'Active assessment not found.'}, status=status.HTTP_404_NOT_FOUND)
    if assessment.deadline and timezone.now() >= assessment.deadline:
        assessment.status = 'completed'
        assessment.completed_at = timezone.now()
        assessment.save(update_fields=['status', 'completed_at'])
        return Response({'detail': 'Assessment deadline has passed.'}, status=status.HTTP_409_CONFLICT)
    problem_id = request.data.get('problem_id')
    code = request.data.get('code')
    if type(problem_id) is not int or not isinstance(code, str):
        return Response({'detail': 'problem_id and code are required.'}, status=status.HTTP_400_BAD_REQUEST)
    entry = AssessmentProblem.objects.filter(assessment=assessment, problem_id=problem_id).first()
    if not entry:
        return Response({'detail': 'Problem is not part of this assessment.'}, status=status.HTTP_400_BAD_REQUEST)
    entry.draft_code = code
    entry.save(update_fields=['draft_code'])
    return Response({'saved': True})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def visit_assessment_question(request, assessment_id):
    assessment = Assessment.objects.filter(pk=assessment_id, user=request.user).first()
    if not assessment or assessment.status != 'in_progress':
        return Response({'detail': 'Active assessment not found.'}, status=status.HTTP_404_NOT_FOUND)
    problem_id = request.data.get('problem_id')
    seconds = request.data.get('seconds', 0)
    entry = AssessmentProblem.objects.filter(assessment=assessment, problem_id=problem_id).first()
    if not entry:
        return Response({'detail': 'Problem is not part of this assessment.'}, status=status.HTTP_400_BAD_REQUEST)
    if type(seconds) is int and seconds > 0:
        entry.time_spent_seconds += seconds
    if entry.status == 'not_visited':
        entry.status = 'visited'
    entry.save(update_fields=['time_spent_seconds', 'status'])
    return Response(AssessmentProblemSerializer(entry).data)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@throttle_classes([CodeExecutionThrottle])
def submit_assessment_question(request, assessment_id):
    assessment = Assessment.objects.filter(pk=assessment_id, user=request.user).first()
    if not assessment or assessment.status != 'in_progress':
        return Response({'detail': 'Active assessment not found.'}, status=status.HTTP_404_NOT_FOUND)
    if assessment.deadline and timezone.now() >= assessment.deadline:
        assessment.status = 'completed'
        assessment.completed_at = timezone.now()
        assessment.save(update_fields=['status', 'completed_at'])
        return Response({'detail': 'Assessment deadline has passed.'}, status=status.HTTP_409_CONFLICT)
    problem_id = request.data.get('problem_id')
    source_code = request.data.get('code')
    if type(problem_id) is not int or not isinstance(source_code, str) or not source_code.strip():
        return Response({'detail': 'problem_id and code are required.'}, status=status.HTTP_400_BAD_REQUEST)
    entry = AssessmentProblem.objects.select_related('problem').filter(
        assessment=assessment, problem_id=problem_id
    ).first()
    if not entry:
        return Response({'detail': 'Problem is not part of this assessment.'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        judged = execute_python_tests(
            source_code,
            entry.problem.execution_config or {},
            [{'input_data': case.input_data, 'expected_output': case.expected_output,
              'is_hidden': case.case_type == ProblemTestCase.CaseType.HIDDEN}
             for case in entry.problem.test_cases.all()],
        )
    except ExecutionProviderConfigurationError as error:
        return Response({'detail': str(error)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
    except ExecutionProviderRateLimitError as error:
        headers = {'Retry-After': str(error.retry_after)} if error.retry_after else None
        return Response({'detail': str(error)}, status=status.HTTP_429_TOO_MANY_REQUESTS, headers=headers)
    except ExecutionProviderError as error:
        return Response({'detail': str(error)}, status=status.HTTP_502_BAD_GATEWAY)

    case_results = []
    total_runtime = 0
    memory_used = None
    for number, (test_case, judged_result) in enumerate(
        zip(entry.problem.test_cases.all(), judged), start=1
    ):
        hidden = test_case.case_type == ProblemTestCase.CaseType.HIDDEN
        outcome = _run_judged_case(entry.problem, judged_result, test_case.expected_output, is_hidden=hidden)
        total_runtime += outcome.get('runtime_ms') or 0
        memory_used = max(memory_used or 0, outcome.get('memory_kb') or 0) or None
        case_results.append({
            'case': number,
            'name': 'Hidden test case' if hidden else test_case.name or f'Sample {number}',
            'is_hidden': hidden,
            **outcome,
        })
        if hidden and outcome['status'] == 'accepted':
            case_results[-1]['message'] = 'Hidden test case passed.'
    failure_status = next((item['status'] for item in case_results if item['status'] != 'accepted'), None)
    overall_status = failure_status or 'accepted'

    with transaction.atomic():
        CodeSubmission.objects.create(
            user=request.user, problem=entry.problem, source_code=source_code,
            mode=CodeSubmission.Mode.SUBMIT, status=overall_status,
            runtime_ms=total_runtime, memory_kb=memory_used, results=case_results,
        )
        AssessmentSubmission.objects.create(
            assessment=assessment, assessment_problem=entry, user=request.user,
            problem=entry.problem, source_code=source_code, status=overall_status,
            runtime_ms=total_runtime, memory_kb=memory_used, results=case_results,
        )
        entry.draft_code = source_code
        entry.submission_count += 1
        entry.status = 'accepted' if overall_status == 'accepted' else 'attempted'
        entry.answered_at = timezone.now()
        entry.save(update_fields=['draft_code', 'submission_count', 'status', 'answered_at'])
    return Response({
        'status': overall_status,
        'all_passed': overall_status == 'accepted',
        'runtime_ms': total_runtime,
        'memory_kb': memory_used,
        'results': case_results,
        'entry': AssessmentProblemSerializer(entry).data,
    })


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def delete_assessment(request, assessment_id):
    assessment = Assessment.objects.filter(pk=assessment_id, user=request.user).first()
    if not assessment:
        return Response({'detail': 'Assessment not found.'}, status=status.HTTP_404_NOT_FOUND)
    assessment.delete()
    return Response({'deleted': True})


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def weekly_assessment(request):
    now = timezone.now()
    problems = UserProblem.objects.filter(
        user=request.user,
        solved=True,
    ).select_related('problem__pattern').order_by('next_revision', 'confidence')

    due_or_weak = [
        item for item in problems
        if item.next_revision is None
        or item.next_revision <= now
        or (item.confidence is not None and item.confidence <= 2)
    ]

    if not due_or_weak:
        due_or_weak = list(problems[:5])

    selected = sorted(
        due_or_weak,
        key=lambda item: (
            0 if item.next_revision is not None and item.next_revision <= now else 1,
            item.confidence if item.confidence is not None else 5,
            item.next_revision or now,
        ),
    )[:5]

    return Response(UserProblemSerializer(selected, many=True).data)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def current_assessment(request):
    generate_milestone_assessments(request.user)
    assessment = Assessment.objects.filter(
        user=request.user,
        trigger_problem_count__isnull=False,
        status__in=['scheduled', 'in_progress'],
    ).order_by('trigger_problem_count').prefetch_related(
        'problems__problem__pattern',
        'problems__problem__patterns',
    ).first()

    now = timezone.now()
    week_start = now - timedelta(days=now.weekday())
    week_start = timezone.make_aware(
        datetime.combine(
            timezone.localtime(week_start).date(),
            time.min,
        ),
        timezone.get_current_timezone(),
    )
    if assessment is None:
        assessment = Assessment.objects.filter(
            user=request.user,
            created_at__gte=week_start,
        ).prefetch_related('problems__problem__pattern', 'problems__problem__patterns').first()
    if assessment is None:
        assessment = generate_weekly_assessment(request.user)
    if assessment is None:
        return Response(None)
    return Response(AssessmentSerializer(assessment).data)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def assessment_history(request):
    assessments = Assessment.objects.filter(user=request.user).prefetch_related(
        'problems__problem__pattern',
        'problems__problem__patterns',
    )
    return Response(AssessmentSerializer(assessments, many=True).data)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def start_assessment(request, assessment_id):
    try:
        assessment = Assessment.objects.select_for_update().get(pk=assessment_id, user=request.user)
    except Assessment.DoesNotExist:
        return Response({'detail': 'Assessment not found.'}, status=status.HTTP_404_NOT_FOUND)
    if assessment.status == 'scheduled':
        assessment.status = 'in_progress'
        assessment.started_at = timezone.now()
        if assessment.time_limit_minutes:
            assessment.deadline = assessment.started_at + timedelta(minutes=assessment.time_limit_minutes)
        assessment.save(update_fields=['status', 'started_at', 'deadline'])
    elif assessment.status != 'in_progress':
        return Response({'detail': 'This assessment has already been completed.'}, status=status.HTTP_409_CONFLICT)
    assessment = Assessment.objects.prefetch_related(
        'problems__problem__pattern',
        'problems__problem__patterns',
    ).get(pk=assessment.pk)
    return Response(AssessmentSerializer(assessment).data)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def submit_assessment_answer(request, assessment_id):
    try:
        assessment = Assessment.objects.select_for_update().get(pk=assessment_id, user=request.user)
    except Assessment.DoesNotExist:
        return Response({'detail': 'Assessment not found.'}, status=status.HTTP_404_NOT_FOUND)
    if assessment.status != 'in_progress':
        return Response({'detail': 'Assessment is not in progress.'}, status=status.HTTP_409_CONFLICT)

    problem_id = request.data.get('problem_id')
    answer = request.data.get('status')
    if answer not in ('solved', 'missed', 'attempted'):
        return Response({'detail': 'status must be solved, missed, or attempted.'}, status=status.HTTP_400_BAD_REQUEST)
    if not isinstance(problem_id, int) or isinstance(problem_id, bool):
        return Response({'detail': 'problem_id must be an integer.'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        entry = AssessmentProblem.objects.get(assessment=assessment, problem_id=problem_id)
    except AssessmentProblem.DoesNotExist:
        return Response({'detail': 'Problem is not part of this assessment.'}, status=status.HTTP_400_BAD_REQUEST)
    entry.status = answer
    entry.answered_at = timezone.now()
    entry.save(update_fields=['status', 'answered_at'])
    return Response(AssessmentProblemSerializer(entry).data)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def finish_assessment(request, assessment_id):
    try:
        assessment = Assessment.objects.get(pk=assessment_id, user=request.user)
    except Assessment.DoesNotExist:
        return Response({'detail': 'Assessment not found.'}, status=status.HTTP_404_NOT_FOUND)
    if assessment.selected_patterns:
        if assessment.status == 'completed':
            pass
        elif assessment.status == 'in_progress':
            now = timezone.now()
            entries = list(assessment.problems.all())
            for entry in entries:
                if entry.status in ('not_visited', 'visited', 'unanswered'):
                    entry.status = 'attempted' if entry.submission_count else 'unattempted'
                    entry.save(update_fields=['status'])
            accepted = sum(entry.status in ('accepted', 'solved') for entry in entries)
            assessment.score_percentage = round(accepted * 100 / assessment.total_problems) if assessment.total_problems else 0
            assessment.status = 'completed'
            assessment.completed_at = now
            assessment.save(update_fields=['status', 'completed_at', 'score_percentage'])
        else:
            return Response({'detail': 'Assessment must be started before it can be completed.'}, status=status.HTTP_409_CONFLICT)
    else:
        try:
            assessment = complete_assessment(assessment)
        except ValueError as error:
            return Response({'detail': str(error)}, status=status.HTTP_409_CONFLICT)
    assessment = Assessment.objects.prefetch_related(
        'problems__problem__pattern',
        'problems__problem__patterns',
    ).get(pk=assessment.pk)
    return Response(AssessmentSerializer(assessment).data)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def dashboard(request):
    user = request.user
    now = timezone.now()
    week_start = now - timedelta(days=7)
    progress_items = UserProblem.objects.filter(
        user=user,
        solved=True,
    ).select_related('problem__pattern')
    events = ReviewEvent.objects.filter(user=user).select_related('problem__pattern')

    pattern_totals = {}
    event_problem_ids = set()
    review_dates = set()
    for event in events:
        pattern = event.problem.pattern
        event_problem_ids.add(event.problem_id)
        review_dates.add(timezone.localdate(event.reviewed_at))
        if pattern is not None:
            totals = pattern_totals.setdefault(pattern.id, {
                'id': pattern.id,
                'name': pattern.p_name,
                'confidence_total': 0,
                'review_count': 0,
            })
            totals['confidence_total'] += event.confidence
            totals['review_count'] += 1

    for progress in progress_items:
        if progress.last_reviewed:
            review_dates.add(timezone.localdate(progress.last_reviewed))
        if progress.confidence is None or progress.problem_id in event_problem_ids:
            continue
        pattern = progress.problem.pattern
        if pattern is None:
            continue
        totals = pattern_totals.setdefault(pattern.id, {
            'id': pattern.id,
            'name': pattern.p_name,
            'confidence_total': 0,
            'review_count': 0,
        })
        totals['confidence_total'] += progress.confidence
        totals['review_count'] += 1

    patterns = [
        {
            'id': totals['id'],
            'name': totals['name'],
            'average_confidence': round(totals['confidence_total'] / totals['review_count'], 2),
            'review_count': totals['review_count'],
        }
        for totals in pattern_totals.values()
    ]
    patterns.sort(key=lambda item: (item['average_confidence'], item['name'].lower()))
    weakest_pattern = patterns[0] if len(patterns) >= 2 else None
    strongest_pattern = patterns[-1] if len(patterns) >= 2 else None

    today = timezone.localdate(now)
    streak, _ = _review_streaks(review_dates, today)

    due_query = UserProblem.objects.filter(user=user, solved=True, next_revision__lte=now)
    completed_due_reviews = events.filter(scheduled_for__gte=week_start, scheduled_for__lte=now).count()
    pending_due_reviews = due_query.filter(next_revision__gte=week_start).count()
    due_review_total = completed_due_reviews + pending_due_reviews
    completion_rate = round(completed_due_reviews * 100 / due_review_total) if due_review_total else 0

    return Response({
        'problems_solved': progress_items.count(),
        'problems_tracked': UserProblemProgress.objects.filter(user=user, is_tracked=True).count(),
        'problems_due_today': due_query.count(),
        'revision_streak': streak,
        'strongest_pattern': strongest_pattern,
        'weakest_pattern': weakest_pattern,
        'pattern_analysis': patterns,
        'revision_completion_rate': completion_rate,
        'completion_window_days': 7,
    })


def _pattern_trends(user):
    reviews_by_pattern = {}
    reviews = ReviewEvent.objects.filter(
        user=user,
        problem__pattern__isnull=False,
    ).annotate(
        review_rank=Window(
            expression=RowNumber(),
            partition_by=[F('problem__pattern_id')],
            order_by=[F('reviewed_at').desc(), F('id').desc()],
        ),
    ).filter(
        review_rank__lte=6,
    ).order_by(
        'problem__pattern_id',
        'review_rank',
    ).values_list(
        'problem__pattern_id',
        'confidence',
    )
    for pattern_id, confidence in reviews.iterator():
        reviews_by_pattern.setdefault(pattern_id, []).append(confidence)

    trends = {}
    for pattern_id, ratings in reviews_by_pattern.items():
        if len(ratings) < 6:
            trends[pattern_id] = 'steady'
            continue
        recent_average = sum(ratings[:3]) / 3
        previous_average = sum(ratings[3:6]) / 3
        if recent_average - previous_average > 0.15:
            trends[pattern_id] = 'improving'
        elif previous_average - recent_average > 0.15:
            trends[pattern_id] = 'declining'
        else:
            trends[pattern_id] = 'steady'
    return trends


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def pattern_strength(request):
    user_progress = UserProblemProgress.objects.filter(
        user=request.user,
        is_tracked=True,
    )
    pattern_rows = list(Pattern.objects.annotate(
        total_problems=Count(
            'problems__sm2_progress',
            filter=Q(
                problems__sm2_progress__user=request.user,
                problems__sm2_progress__is_tracked=True,
            ),
            distinct=True,
        ),
        average_confidence=Avg(
            'problems__sm2_progress__confidence_rating',
            filter=Q(
                problems__sm2_progress__user=request.user,
                problems__sm2_progress__is_tracked=True,
                problems__sm2_progress__confidence_rating__gt=0,
            ),
        ),
    ).order_by('p_name'))
    summary = user_progress.aggregate(
        total_problems=Count('id'),
        average_confidence=Avg('confidence_rating', filter=Q(confidence_rating__gt=0)),
    )
    trends = _pattern_trends(request.user)
    patterns = [
        {
            'pattern_id': pattern.id,
            'pattern_name': pattern.p_name,
            'average_confidence': round(pattern.average_confidence, 2) if pattern.average_confidence is not None else None,
            'total_problems': pattern.total_problems,
            'trend': trends.get(pattern.id, 'steady'),
        }
        for pattern in pattern_rows
    ]
    ranked_patterns = [pattern for pattern in patterns if pattern['average_confidence'] is not None]
    ranked_patterns.sort(key=lambda pattern: (-pattern['average_confidence'], pattern['pattern_name'].lower()))
    response_data = {
        'patterns': patterns,
        'strongest': ranked_patterns[:3],
        'weakest': sorted(
            ranked_patterns,
            key=lambda pattern: (pattern['average_confidence'], pattern['pattern_name'].lower()),
        )[:3],
        'summary': {
            'total_problems': summary['total_problems'],
            'average_confidence': round(summary['average_confidence'], 2) if summary['average_confidence'] is not None else None,
        },
    }
    return Response(PatternStrengthResponseSerializer(response_data).data)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def recommendations(request):
    user = request.user
    now = timezone.now()
    cutoff = now - timedelta(days=7)
    pattern_rows = list(Pattern.objects.annotate(
        total_problems=Count(
            'problems__sm2_progress',
            filter=Q(
                problems__sm2_progress__user=user,
                problems__sm2_progress__is_tracked=True,
            ),
            distinct=True,
        ),
        average_confidence=Avg(
            'problems__sm2_progress__confidence_rating',
            filter=Q(
                problems__sm2_progress__user=user,
                problems__sm2_progress__is_tracked=True,
                problems__sm2_progress__confidence_rating__gt=0,
            ),
        ),
    ).order_by('p_name'))
    pattern_by_id = {pattern.id: pattern for pattern in pattern_rows}
    tracked_progress = list(UserProblemProgress.objects.filter(
        user=user,
        is_tracked=True,
    ).select_related('problem'))
    progress_by_pattern = {}
    for progress in tracked_progress:
        pattern_id = progress.problem.pattern_id
        if pattern_id is not None:
            progress_by_pattern.setdefault(pattern_id, []).append(progress)

    recommendations_list = []

    def add_recommendation(kind, title, description, priority, pattern_id, pattern_name, problem_ids, action_label):
        recommendations_list.append({
            'type': kind,
            'title': title,
            'description': description,
            'priority': priority,
            'pattern_id': pattern_id,
            'pattern_name': pattern_name,
            'problem_ids': problem_ids,
            'action_label': action_label,
        })

    for pattern in pattern_rows:
        if pattern.average_confidence is not None and pattern.average_confidence < 3:
            ids = [
                progress.problem_id
                for progress in progress_by_pattern.get(pattern.id, [])
                if 0 < progress.confidence_rating < 3
            ][:5]
            if ids:
                add_recommendation(
                    'weak_pattern',
                    f'Review {pattern.p_name}',
                    f'Your average confidence is {pattern.average_confidence:.1f}/5 for this pattern.',
                    2,
                    pattern.id,
                    pattern.p_name,
                    ids,
                    'Review weak problems',
                )

    overdue_by_pattern = {}
    for progress in UserProblemProgress.objects.filter(
        user=user,
        is_tracked=True,
        next_review_date__lt=cutoff,
    ).select_related('problem__pattern').order_by('next_review_date'):
        pattern = progress.problem.pattern
        pattern_id = pattern.id if pattern else None
        pattern_name = pattern.p_name if pattern else 'Uncategorized'
        group = overdue_by_pattern.setdefault((pattern_id, pattern_name), [])
        group.append(progress.problem_id)
    for (pattern_id, pattern_name), problem_ids in overdue_by_pattern.items():
        add_recommendation(
            'overdue',
            f'Review overdue {pattern_name} problems',
            f'{len(problem_ids)} problem{"" if len(problem_ids) == 1 else "s"} overdue by more than 7 days.',
            1,
            pattern_id,
            pattern_name,
            problem_ids[:5],
            'Review overdue problems',
        )

    trends = _pattern_trends(user)
    for pattern_id, trend in trends.items():
        if trend == 'declining':
            pattern = pattern_by_id.get(pattern_id)
            if pattern is None:
                continue
            ids = [progress.problem_id for progress in progress_by_pattern.get(pattern_id, [])][:5]
            if ids:
                add_recommendation(
                    'declining',
                    f'Confidence is declining in {pattern.p_name}',
                    'Your last 3 reviews averaged lower than the 3 before them.',
                    2,
                    pattern.id,
                    pattern.p_name,
                    ids,
                    'Practice this pattern',
                )

    tracked_problem = UserProblemProgress.objects.filter(
        user=user,
        problem_id=OuterRef('pk'),
        is_tracked=True,
    )
    unstarted_problem_ids = {}
    for pattern_id, problem_id in Problem.objects.filter(
        pattern_id__isnull=False,
    ).annotate(
        is_tracked=Exists(tracked_problem),
    ).filter(
        is_tracked=False,
    ).order_by('id').values_list('pattern_id', 'id'):
        problem_ids = unstarted_problem_ids.setdefault(pattern_id, [])
        if len(problem_ids) < 5:
            problem_ids.append(problem_id)

    for pattern in pattern_rows:
        if pattern.total_problems != 0:
            continue
        problem_ids = unstarted_problem_ids.get(pattern.id, [])
        if problem_ids:
            add_recommendation(
                'not_started',
                f'Start {pattern.p_name}',
                f'You have not added any {pattern.p_name} problems to your review plan.',
                3,
                pattern.id,
                pattern.p_name,
                problem_ids,
                'Explore these problems',
            )

    all_problem_ids = {
        problem_id
        for recommendation in recommendations_list
        for problem_id in recommendation['problem_ids']
    }
    problems_by_id = {
        problem['id']: problem
        for problem in Problem.objects.filter(id__in=all_problem_ids).values('id', 'title', 'difficulty', 'link')
    }
    for recommendation in recommendations_list:
        recommendation['problems'] = [
            problems_by_id[problem_id]
            for problem_id in recommendation['problem_ids']
            if problem_id in problems_by_id
        ]

    recommendations_list.sort(key=lambda item: (item['priority'], item['title'].lower()))
    return Response(RecommendationSerializer(recommendations_list, many=True).data)


def _daily_review_window(days):
    today = timezone.localdate()
    first_day = today - timedelta(days=days - 1)
    start = timezone.make_aware(datetime.combine(first_day, time.min), timezone.get_current_timezone())
    end = timezone.make_aware(datetime.combine(today + timedelta(days=1), time.min), timezone.get_current_timezone())
    return first_day, today, start, end


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def activity_heatmap(request):
    requested_days = request.query_params.get('days', '90')
    if requested_days == 'year':
        today = timezone.localdate()
        start_of_year_window = today.replace(year=today.year - 1, day=1)
        days = (today - start_of_year_window).days + 1
    else:
        try:
            days = int(requested_days)
        except (TypeError, ValueError):
            return Response({'detail': 'days must be 90, 365, or year.'}, status=status.HTTP_400_BAD_REQUEST)
        if days not in (90, 365):
            return Response({'detail': 'days must be 90, 365, or year.'}, status=status.HTTP_400_BAD_REQUEST)

    first_day, today, start, end = _daily_review_window(days)
    counts = {
        row['review_day']: row['count']
        for row in ReviewEvent.objects.filter(
            user=request.user,
            reviewed_at__gte=start,
            reviewed_at__lt=end,
        ).annotate(review_day=TruncDate('reviewed_at')).values('review_day').annotate(
            count=Count('id'),
        ).order_by('review_day')
    }
    data = [
        {'date': first_day + timedelta(days=offset), 'count': counts.get(first_day + timedelta(days=offset), 0)}
        for offset in range((today - first_day).days + 1)
    ]
    return Response(ActivityHeatmapDaySerializer(data, many=True).data)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def confidence_trend(request):
    first_day, today, start, end = _daily_review_window(30)
    averages = {
        row['review_day']: row
        for row in ReviewEvent.objects.filter(
            user=request.user,
            reviewed_at__gte=start,
            reviewed_at__lt=end,
        ).annotate(review_day=TruncDate('reviewed_at')).values('review_day').annotate(
            average_confidence=Avg('confidence'),
            review_count=Count('id'),
        ).order_by('review_day')
    }
    data = []
    for offset in range((today - first_day).days + 1):
        review_day = first_day + timedelta(days=offset)
        row = averages.get(review_day)
        data.append({
            'date': review_day,
            'average_confidence': round(row['average_confidence'], 2) if row else None,
            'review_count': row['review_count'] if row else 0,
        })
    return Response(ConfidenceTrendDaySerializer(data, many=True).data)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def mark_problem_solved(request, problem_id):
    try:
        problem = Problem.objects.get(id=problem_id)
    except Problem.DoesNotExist:
        return Response(
            {'detail': 'Problem not found.'},
            status=status.HTTP_404_NOT_FOUND,
        )

    confidence = request.data.get('confidence')
    if confidence is None:
        confidence = 3

    try:
        confidence = int(confidence)
    except (TypeError, ValueError):
        return Response(
            {'detail': 'Confidence must be an integer between 1 and 5.'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    if confidence < 1 or confidence > 5:
        return Response(
            {'detail': 'Confidence must be between 1 and 5.'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    solved = request.data.get('solved', True)
    if solved not in (True, False):
        return Response(
            {'detail': 'solved must be true or false.'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    progress, _ = UserProblem.objects.get_or_create(
        user=request.user,
        problem=problem,
    )

    if not solved:
        progress.solved = False
        progress.save(update_fields=['solved'])
        return Response(UserProblemSerializer(progress).data, status=status.HTTP_200_OK)

    reviewed_at = timezone.now()
    scheduled_for = progress.next_revision if progress.revision_count else None
    progress.solved = True
    progress.confidence = confidence
    progress.last_reviewed = reviewed_at
    progress.revision_count = (progress.revision_count or 0) + 1
    progress.next_revision = next_revision_for(
        confidence=confidence,
        difficulty=problem.difficulty,
        revision_count=progress.revision_count - 1,
    )
    progress.save()
    ReviewEvent.objects.create(
        user=request.user,
        problem=problem,
        confidence=confidence,
        scheduled_for=scheduled_for,
        reviewed_at=reviewed_at,
    )

    return Response(UserProblemSerializer(progress).data, status=status.HTTP_200_OK)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def logout(request):
    refresh_token = request.data.get('refresh')
    if not refresh_token:
        return Response(
            {'detail': 'A refresh token is required.'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    try:
        RefreshToken(refresh_token).blacklist()
    except Exception:
        return Response(
            {'detail': 'Invalid or expired refresh token.'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    return Response(status=status.HTTP_205_RESET_CONTENT)
    