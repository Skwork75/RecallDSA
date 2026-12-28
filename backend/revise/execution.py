import base64
import json
import logging
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from django.conf import settings


logger = logging.getLogger(__name__)
RESULT_MARKER = '__RECALLDSA_RESULT__:'
MAX_SOURCE_LENGTH = 50000
MAX_INPUT_LENGTH = 20000


class ExecutionProviderConfigurationError(Exception):
    pass


class ExecutionProviderError(Exception):
    pass


def build_runner_source(source_code, execution_config):
    payload = {
        'source': base64.b64encode(source_code.encode('utf-8')).decode('ascii'),
        'config': execution_config,
    }
    return f'''
import base64
import contextlib
import io
import json
import sys
import traceback

_payload = json.loads({json.dumps(json.dumps(payload, ensure_ascii=False))})
_source = base64.b64decode(_payload["source"]).decode("utf-8")
_namespace = {{"__name__": "__main__"}}
_captured_stdout = io.StringIO()
_captured_stderr = io.StringIO()

class TreeNode:
    def __init__(self, val=0, left=None, right=None):
        self.val = val
        self.left = left
        self.right = right

class ListNode:
    def __init__(self, val=0, next=None):
        self.val = val
        self.next = next

_namespace["TreeNode"] = TreeNode
_namespace["ListNode"] = ListNode

def _tree_from_level_order(values):
    if not values or values[0] is None:
        return None
    root = TreeNode(values[0])
    queue = [root]
    index = 1
    parent_index = 0
    while index < len(values) and parent_index < len(queue):
        parent = queue[parent_index]
        parent_index += 1
        if index < len(values) and values[index] is not None:
            parent.left = TreeNode(values[index])
            queue.append(parent.left)
        index += 1
        if index < len(values) and values[index] is not None:
            parent.right = TreeNode(values[index])
            queue.append(parent.right)
        index += 1
    return root

def _jsonable(value):
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if isinstance(value, dict):
        return {{str(key): _jsonable(item) for key, item in value.items()}}
    if hasattr(value, "val") and hasattr(value, "next"):
        result = []
        seen = set()
        while value is not None and id(value) not in seen:
            seen.add(id(value))
            result.append(_jsonable(value.val))
            value = value.next
        return result
    raise TypeError("The solution returned a value that cannot be represented as JSON.")

def _emit(value):
    print({json.dumps(RESULT_MARKER)} + json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")))

try:
    compile(_source, "<solution>", "exec")
    _config = _payload["config"]
    _mode = _config.get("mode")
    _raw_input = sys.stdin.read()
    _input = _raw_input if _mode == "stdio" else json.loads(_raw_input or "null")
    if _mode == "stdio":
        sys.stdin = io.StringIO(_input if isinstance(_input, str) else json.dumps(_input))
    with contextlib.redirect_stdout(_captured_stdout), contextlib.redirect_stderr(_captured_stderr):
        exec(compile(_source, "<solution>", "exec"), _namespace)
        if _mode == "stdio":
            _result = " ".join(_captured_stdout.getvalue().split())
        elif _mode == "design":
            _class = _namespace[_config["class_name"]]
            _operations = _input["operations"]
            _arguments = _input["arguments"]
            _instance = None
            _result = []
            for _index, _operation in enumerate(_operations):
                _args = _arguments[_index]
                if _index == 0:
                    _instance = _class(*_args)
                    _result.append(None)
                else:
                    _result.append(getattr(_instance, _operation)(*_args))
            _result = _jsonable(_result)
        else:
            if isinstance(_input, list):
                _args, _kwargs = list(_input), {{}}
            elif isinstance(_input, dict) and ("args" in _input or "kwargs" in _input):
                _args = list(_input.get("args", []))
                _kwargs = dict(_input.get("kwargs", {{}}))
            elif isinstance(_input, dict):
                _parameters = _config.get("parameters", [])
                _args = [_input[name] for name in _parameters] if _parameters else []
                _kwargs = {{}} if _parameters else dict(_input)
            else:
                _args, _kwargs = [_input], {{}}
            for _tree_index in _config.get("tree_argument_indexes", []):
                if _tree_index < len(_args):
                    _args[_tree_index] = _tree_from_level_order(_args[_tree_index])
            _class_name = _config.get("class_name")
            _instance = _namespace[_class_name]() if _class_name else None
            _callable = getattr(_instance, _config["function_name"]) if _instance is not None else _namespace[_config["function_name"]]
            _result = _jsonable(_callable(*_args, **_kwargs))
    _emit({{"result": _result}})
except SyntaxError as _error:
    _emit({{"error": {{"type": "SyntaxError", "message": _error.msg, "line": _error.lineno}}}})
    sys.exit(1)
except Exception as _error:
    _frames = traceback.extract_tb(sys.exc_info()[2])
    _solution_frame = next((frame for frame in reversed(_frames) if frame.filename == "<solution>"), None)
    _emit({{"error": {{
        "type": type(_error).__name__,
        "message": str(_error)[:1000],
        "line": _solution_frame.lineno if _solution_frame else None
    }}}})
    sys.exit(1)
'''


class ExecutionProviderRateLimitError(ExecutionProviderError):
    def __init__(self, message, retry_after=None):
        super().__init__(message)
        self.retry_after = retry_after


PROVIDER_URL = 'https://api.onlinecompiler.io'
COMPILER_ID = 'python-3.14'
MAX_TESTS_PER_REQUEST = 32
PROVIDER_RESPONSE_LIMIT = 4 * 1024 * 1024


def _require_api_key():
    if not settings.ONLINECOMPILER_API_KEY:
        raise ExecutionProviderConfigurationError(
            'Python execution is not configured. Set ONLINECOMPILER_API_KEY in backend/.env.'
        )


def _provider_request(path, payload, timeout):
    _require_api_key()
    data = json.dumps(payload, ensure_ascii=False).encode('utf-8')
    request = Request(
        f'{PROVIDER_URL}{path}',
        data=data,
        headers={
            'Authorization': settings.ONLINECOMPILER_API_KEY,
            'Content-Type': 'application/json',
            'Accept': 'application/json',
        },
        method='POST',
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            response_data = response.read(PROVIDER_RESPONSE_LIMIT + 1)
    except HTTPError as error:
        if error.code in (401, 403, 404):
            logger.warning('OnlineCompiler rejected the configured API key with HTTP %s.', error.code)
            raise ExecutionProviderConfigurationError(
                'OnlineCompiler rejected the API key. Verify ONLINECOMPILER_API_KEY.'
            ) from error
        if error.code == 429:
            raw_retry_after = error.headers.get('Retry-After') if error.headers else None
            retry_after = int(raw_retry_after) if raw_retry_after and raw_retry_after.isdigit() else None
            raise ExecutionProviderRateLimitError(
                'OnlineCompiler rate limit reached. Wait before trying again.',
                retry_after=retry_after,
            ) from error
        if error.code >= 500:
            logger.warning('OnlineCompiler returned HTTP %s.', error.code)
            raise ExecutionProviderError('OnlineCompiler is temporarily unavailable. Please try again.') from error
        logger.warning('OnlineCompiler rejected a request with HTTP %s.', error.code)
        raise ExecutionProviderError(
            f'OnlineCompiler rejected the execution request (HTTP {error.code}).'
        ) from error
    except (URLError, TimeoutError, OSError) as error:
        logger.warning('OnlineCompiler request failed: %s', type(error).__name__)
        raise ExecutionProviderError(
            'OnlineCompiler could not be reached in time. Please try again.'
        ) from error

    if len(response_data) > PROVIDER_RESPONSE_LIMIT:
        raise ExecutionProviderError('OnlineCompiler returned an oversized response.')
    try:
        result = json.loads(response_data.decode('utf-8'))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ExecutionProviderError('OnlineCompiler returned an invalid response.') from error
    if not isinstance(result, dict):
        raise ExecutionProviderError('OnlineCompiler returned an invalid response.')
    if result.get('error') and not any(key in result for key in ('status', 'tests', 'output')):
        raise ExecutionProviderError('OnlineCompiler could not process the execution request.')
    return result


def _input_text(input_data, mode):
    if mode == 'stdio':
        return input_data if isinstance(input_data, str) else json.dumps(input_data, ensure_ascii=False)
    return json.dumps(input_data, ensure_ascii=False, separators=(',', ':'))


def _expected_runner_output(expected_output, mode):
    if mode == 'stdio':
        expected_output = expected_output if isinstance(expected_output, str) else json.dumps(
            expected_output, ensure_ascii=False
        )
        expected_output = ' '.join(expected_output.split())
    return RESULT_MARKER + json.dumps(
        {'result': expected_output},
        sort_keys=True,
        separators=(',', ':'),
        ensure_ascii=False,
    ) + '\n'


def _time_limit():
    return min(max(float(settings.ONLINECOMPILER_TIME_LIMIT), 0.5), 3)


def _memory_limit():
    return min(max(int(settings.ONLINECOMPILER_MEMORY_LIMIT_MB), 16), 512)


def _time_in_ms(value):
    try:
        return int(float(value) * 1000) if value is not None else None
    except (TypeError, ValueError):
        return None


def _memory_in_kb(value):
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _sync_status(result):
    if result.get('exit_code') == 124 or result.get('status') == 'timeout':
        return 'time_limit_exceeded'
    if result.get('exit_code') == 137:
        return 'memory_limit_exceeded'
    if result.get('status') == 'success' and result.get('exit_code') == 0:
        return 'completed'
    return 'runtime_error' if result.get('exit_code') not in (None, 0) else 'execution_error'


def execute_python(source_code, execution_config, input_data):
    mode = execution_config.get('mode')
    source = build_runner_source(source_code, execution_config)
    result = _provider_request(
        '/api/run-code-sync/',
        {
            'compiler': COMPILER_ID,
            'code': source,
            'input': _input_text(input_data, mode),
            'time_limit': _time_limit(),
            'memory_limit': _memory_limit(),
        },
        timeout=20,
    )
    output = result.get('output') if isinstance(result.get('output'), str) else ''
    error = result.get('error') if isinstance(result.get('error'), str) else ''
    provider_status = _sync_status(result)
    if RESULT_MARKER in output and provider_status == 'runtime_error':
        provider_status = 'completed'
    message = {
        'time_limit_exceeded': 'Execution exceeded the allowed time limit.',
        'memory_limit_exceeded': 'Execution exceeded the allowed memory limit.',
        'execution_error': 'OnlineCompiler could not execute this program.',
    }.get(provider_status, error or result.get('status', ''))
    return {
        'status': provider_status,
        'stdout': output,
        'stderr': error,
        'message': message,
        'runtime_ms': _time_in_ms(result.get('time')),
        'memory_kb': _memory_in_kb(result.get('memory')),
        'exit_code': result.get('exit_code'),
    }


def execute_python_tests(source_code, execution_config, test_cases):
    _require_api_key()
    if not test_cases:
        raise ExecutionProviderError('At least one test case is required for judging.')
    mode = execution_config.get('mode')
    source = build_runner_source(source_code, execution_config)
    all_results = []
    for offset in range(0, len(test_cases), MAX_TESTS_PER_REQUEST):
        cases = test_cases[offset:offset + MAX_TESTS_PER_REQUEST]
        provider_tests = [
            {
                'input': _input_text(test_case['input_data'], mode),
                'expected_output': _expected_runner_output(test_case['expected_output'], mode),
                'hidden': bool(test_case.get('is_hidden')),
            }
            for test_case in cases
        ]
        result = _provider_request(
            '/api/run-tests/',
            {
                'compiler': COMPILER_ID,
                'code': source,
                'tests': provider_tests,
                'time_limit': _time_limit(),
                'memory_limit': _memory_limit(),
                'checker': 'exact',
                'stop_on_failure': False,
            },
            timeout=70,
        )
        if result.get('verdict') == 'incomplete':
            raise ExecutionProviderError(
                'OnlineCompiler could not start every test. Retry the submission.'
            )
        provider_results = result.get('tests')
        if not isinstance(provider_results, list) or len(provider_results) != len(cases):
            raise ExecutionProviderError('OnlineCompiler returned an incomplete test result.')
        for provider_result in provider_results:
            if not isinstance(provider_result, dict):
                raise ExecutionProviderError('OnlineCompiler returned an invalid test result.')
            all_results.append({
                'status': provider_result.get('verdict', 'internal_error'),
                'output': provider_result.get('output', ''),
                'error': provider_result.get('error', ''),
                'runtime_ms': _time_in_ms(provider_result.get('time')),
                'memory_kb': _memory_in_kb(provider_result.get('memory')),
                'exit_code': provider_result.get('exit_code'),
                'truncated': bool(provider_result.get('truncated')),
            })
    return all_results
