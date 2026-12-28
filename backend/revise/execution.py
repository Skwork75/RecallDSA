import base64
import json
import logging
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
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


def build_runner_source(source_code, execution_config, input_data):
    payload = {
        'source': base64.b64encode(source_code.encode('utf-8')).decode('ascii'),
        'config': execution_config,
        'input': input_data,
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
_captured = io.StringIO()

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
    print({json.dumps(RESULT_MARKER)} + json.dumps(value, ensure_ascii=False, separators=(",", ":")))

try:
    compile(_source, "<solution>", "exec")
    _config = _payload["config"]
    _input = _payload["input"]
    _mode = _config.get("mode")
    if _mode == "stdio":
        sys.stdin = io.StringIO(_input if isinstance(_input, str) else json.dumps(_input))
    with contextlib.redirect_stdout(_captured), contextlib.redirect_stderr(_captured):
        exec(compile(_source, "<solution>", "exec"), _namespace)
        if _mode == "stdio":
            _result = _captured.getvalue()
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
    _emit({{"result": _result, "stdout": _captured.getvalue()[:4000]}})
except SyntaxError as _error:
    _emit({{"error": {{"type": "SyntaxError", "message": _error.msg, "line": _error.lineno}}}})
except Exception as _error:
    _frames = traceback.extract_tb(sys.exc_info()[2])
    _solution_frame = next((frame for frame in reversed(_frames) if frame.filename == "<solution>"), None)
    _emit({{"error": {{
        "type": type(_error).__name__,
        "message": str(_error)[:1000],
        "line": _solution_frame.lineno if _solution_frame else None
    }}}})
'''


def _provider_headers():
    headers = {'Content-Type': 'application/json', 'Accept': 'application/json'}
    if settings.JUDGE0_API_KEY:
        headers['X-Auth-Token'] = settings.JUDGE0_API_KEY
    if settings.JUDGE0_API_HOST:
        headers['X-RapidAPI-Host'] = settings.JUDGE0_API_HOST
        if settings.JUDGE0_API_KEY:
            headers['X-RapidAPI-Key'] = settings.JUDGE0_API_KEY
    return headers


def _decode_provider_field(value):
    if not value:
        return ''
    try:
        return base64.b64decode(value).decode('utf-8', errors='replace')
    except (ValueError, TypeError):
        return str(value)


def _provider_request(url, method='GET', payload=None):
    data = json.dumps(payload).encode('utf-8') if payload is not None else None
    request = Request(url, data=data, headers=_provider_headers(), method=method)
    try:
        with urlopen(request, timeout=6) as response:
            return json.loads(response.read(256 * 1024).decode('utf-8'))
    except HTTPError as error:
        logger.warning('Judge0 request failed with HTTP status %s.', error.code)
        raise ExecutionProviderError('The code execution provider rejected the request.') from error
    except (URLError, TimeoutError) as error:
        logger.warning('Judge0 is unavailable: %s', type(error).__name__)
        raise ExecutionProviderError('The code execution provider is unavailable. Please try again.') from error
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ExecutionProviderError('The code execution provider returned an invalid response.') from error


def execute_python(source_code, execution_config, input_data):
    provider_url = settings.JUDGE0_API_URL
    if not provider_url:
        raise ExecutionProviderConfigurationError(
            'Python execution is not configured. Set JUDGE0_API_URL on the backend.'
        )
    parsed_url = urlparse(provider_url)
    is_local = parsed_url.hostname in ('localhost', '127.0.0.1', '::1')
    if parsed_url.scheme != 'https' and not (parsed_url.scheme == 'http' and is_local):
        raise ExecutionProviderConfigurationError(
            'JUDGE0_API_URL must use HTTPS, except for a local development provider.'
        )
    if not parsed_url.netloc:
        raise ExecutionProviderConfigurationError('JUDGE0_API_URL is invalid.')

    source = build_runner_source(source_code, execution_config, input_data)
    cpu_time_limit = min(max(settings.JUDGE0_CPU_TIME_LIMIT, 0.5), 3)
    wall_time_limit = min(max(settings.JUDGE0_WALL_TIME_LIMIT, 1), 8)
    memory_limit = min(max(settings.JUDGE0_MEMORY_LIMIT_KB, 32768), 262144)
    submission = _provider_request(
        f'{provider_url}/submissions?base64_encoded=true&wait=false',
        method='POST',
        payload={
            'language_id': settings.JUDGE0_PYTHON_LANGUAGE_ID,
            'source_code': base64.b64encode(source.encode('utf-8')).decode('ascii'),
            'stdin': '',
            'cpu_time_limit': cpu_time_limit,
            'wall_time_limit': wall_time_limit,
            'memory_limit': memory_limit,
            'enable_network': False,
        },
    )
    token = submission.get('token') if isinstance(submission, dict) else None
    if not isinstance(token, str) or not token:
        raise ExecutionProviderError('The code execution provider did not return a job token.')

    deadline = time.monotonic() + 15
    result = submission
    while time.monotonic() < deadline:
        result = _provider_request(
            f'{provider_url}/submissions/{token}?base64_encoded=true&fields=status,stdout,stderr,compile_output,message,time,memory',
        )
        status_data = result.get('status') if isinstance(result, dict) else None
        status_id = status_data.get('id') if isinstance(status_data, dict) else None
        if status_id not in (1, 2):
            break
        time.sleep(0.2)
    else:
        return {'status': 'time_limit_exceeded', 'stdout': '', 'stderr': 'The provider execution deadline was exceeded.', 'runtime_ms': None, 'memory_kb': None}

    status_data = result.get('status') if isinstance(result, dict) else None
    status_id = status_data.get('id') if isinstance(status_data, dict) else None
    status_map = {
        3: 'completed',
        4: 'wrong_answer',
        5: 'time_limit_exceeded',
        6: 'syntax_error',
        7: 'runtime_error',
        8: 'runtime_error',
        9: 'runtime_error',
        10: 'memory_limit_exceeded',
        11: 'runtime_error',
        12: 'runtime_error',
        13: 'execution_error',
        14: 'execution_error',
    }
    provider_status = status_map.get(status_id, 'execution_error')
    return {
        'status': provider_status,
        'stdout': _decode_provider_field(result.get('stdout')),
        'stderr': _decode_provider_field(result.get('stderr')),
        'compile_output': _decode_provider_field(result.get('compile_output')),
        'message': _decode_provider_field(result.get('message')),
        'runtime_ms': int(float(result['time']) * 1000) if result.get('time') else None,
        'memory_kb': result.get('memory') if isinstance(result.get('memory'), int) else None,
    }
