from django.core.management.base import BaseCommand

from revise.models import Problem, ProblemTestCase


PROBLEM_CONFIGS = {
    230: ('function', 'Solution', 'kthSmallest', ['root', 'k'], [0], '''class Solution:
    def kthSmallest(self, root, k):
        pass
'''),
    704: ('function', 'Solution', 'search', ['nums', 'target'], [], '''class Solution:
    def search(self, nums: list[int], target: int) -> int:
        pass
'''),
    3: ('function', 'Solution', 'lengthOfLongestSubstring', ['s'], [], '''class Solution:
    def lengthOfLongestSubstring(self, s: str) -> int:
        pass
'''),
    1: ('function', 'Solution', 'twoSum', ['nums', 'target'], [], '''class Solution:
    def twoSum(self, nums: list[int], target: int) -> list[int]:
        pass
'''),
    121: ('function', 'Solution', 'maxProfit', ['prices'], [], '''class Solution:
    def maxProfit(self, prices: list[int]) -> int:
        pass
'''),
    217: ('function', 'Solution', 'containsDuplicate', ['nums'], [], '''class Solution:
    def containsDuplicate(self, nums: list[int]) -> bool:
        pass
'''),
    238: ('function', 'Solution', 'productExceptSelf', ['nums'], [], '''class Solution:
    def productExceptSelf(self, nums: list[int]) -> list[int]:
        pass
'''),
    53: ('function', 'Solution', 'maxSubArray', ['nums'], [], '''class Solution:
    def maxSubArray(self, nums: list[int]) -> int:
        pass
'''),
    207: ('function', 'Solution', 'canFinish', ['numCourses', 'prerequisites'], [], '''class Solution:
    def canFinish(self, numCourses: int, prerequisites: list[list[int]]) -> bool:
        pass
'''),
    150: ('function', 'Solution', 'evalRPN', ['tokens'], [], '''class Solution:
    def evalRPN(self, tokens: list[str]) -> int:
        pass
'''),
    3105: ('function', 'Solution', 'longestMonotonicSubarray', ['nums'], [], '''class Solution:
    def longestMonotonicSubarray(self, nums: list[int]) -> int:
        pass
'''),
    2747: ('function', 'Solution', 'countServers', ['n', 'logs', 'x', 'queries'], [], '''class Solution:
    def countServers(self, n: int, logs: list[list[int]], x: int, queries: list[int]) -> list[int]:
        pass
'''),
    1267: ('function', 'Solution', 'countServers', ['grid'], [], '''class Solution:
    def countServers(self, grid: list[list[int]]) -> int:
        pass
'''),
    3693: ('function', 'Solution', 'climbStairs', ['n', 'costs'], [], '''class Solution:
    def climbStairs(self, n: int, costs: list[int]) -> int:
        pass
'''),
    3789: ('function', 'Solution', 'minimumCost', ['cost1', 'cost2', 'costBoth', 'need1', 'need2'], [], '''class Solution:
    def minimumCost(self, cost1: int, cost2: int, costBoth: int, need1: int, need2: int) -> int:
        pass
'''),
    2914: ('function', 'Solution', 'minChanges', ['s'], [], '''class Solution:
    def minChanges(self, s: str) -> int:
        pass
'''),
    205: ('function', 'Solution', 'isIsomorphic', ['s', 't'], [], '''class Solution:
    def isIsomorphic(self, s: str, t: str) -> bool:
        pass
'''),
    2243: ('function', 'Solution', 'digitSum', ['s', 'k'], [], '''class Solution:
    def digitSum(self, s: str, k: int) -> str:
        pass
'''),
    4113: ('function', 'Solution', 'maxDifference', ['nums'], [], '''class Solution:
    def maxDifference(self, nums: list[int]) -> int:
        pass
'''),
    4111: ('function', 'Solution', 'countConsistent', ['nums'], [], '''class Solution:
    def countConsistent(self, nums: list[int]) -> int:
        pass
'''),
    3894: ('function', 'Solution', 'trafficSignal', ['timer'], [], '''class Solution:
    def trafficSignal(self, timer: int) -> str:
        pass
'''),
    4155: ('function', 'Solution', 'countSubarrays', ['nums'], [], '''class Solution:
    def countSubarrays(self, nums: list[int]) -> int:
        pass
'''),
    4154: ('function', 'Solution', 'findPermutationDifference', ['s', 't'], [], '''class Solution:
    def findPermutationDifference(self, s: str, t: str) -> int:
        pass
'''),
    4153: ('function', 'Solution', 'maxLevel', ['x', 'fastRate', 'slowRate', 't'], [], '''class Solution:
    def maxLevel(self, x: int, fastRate: int, slowRate: int, t: int) -> int:
        pass
'''),
    3842: ('function', 'Solution', 'toggleLightBulbs', ['bulbs'], [], '''class Solution:
    def toggleLightBulbs(self, bulbs: list[int]) -> list[int]:
        pass
'''),
    3964: ('function', 'Solution', 'minLights', ['lights'], [], '''class Solution:
    def minLights(self, lights: list[int]) -> int:
        pass
'''),
    304: ('design', 'NumMatrix', '', [], [], '''class NumMatrix:
    def __init__(self, matrix: list[list[int]]):
        pass

    def sumRegion(self, row1: int, col1: int, row2: int, col2: int) -> int:
        pass
'''),
    303: ('design', 'NumArray', '', [], [], '''class NumArray:
    def __init__(self, nums: list[int]):
        pass

    def sumRange(self, left: int, right: int) -> int:
        pass
'''),
}


def _function_cases(problem_id):
    examples = {
        230: [
            ([[3, 1, 4, None, 2], 1], 1, 'BST example 1'),
            ([[5, 3, 6, 2, 4, None, None, 1], 3], 3, 'BST example 2'),
            ([[1], 1], 1, 'Single-node tree'),
        ],
        704: [
            ([[-1, 0, 3, 5, 9, 12], 9], 4, 'Binary search example 1'),
            ([[5], 5], 0, 'Binary search example 2'),
            ([[1, 2], 2], 1, 'Target at final index'),
        ],
        3: [
            (['abcabcbb'], 3, 'Substring example 1'),
            (['bbbbb'], 1, 'Substring example 2'),
            (['pwwkew'], 3, 'Substring example 3'),
        ],
        1: [
            ([[2, 7, 11, 15], 9], [0, 1], 'Two Sum example 1'),
            ([[3, 2, 4], 6], [1, 2], 'Two Sum example 2'),
            ([[3, 3], 6], [0, 1], 'Duplicate values'),
        ],
        121: [
            ([[7, 1, 5, 3, 6, 4]], 5, 'Stock example 1'),
            ([[7, 6, 4, 3, 1]], 0, 'Stock example 2'),
            ([[1, 2]], 1, 'Single profitable transaction'),
        ],
        217: [
            ([[1, 2, 3, 1]], True, 'Duplicate example 1'),
            ([[1, 2, 3, 4]], False, 'Duplicate example 2'),
            ([[1]], False, 'Single value'),
        ],
        238: [
            ([[1, 2, 3, 4]], [24, 12, 8, 6], 'Product example 1'),
            ([[-1, 1, 0, -3, 3]], [0, 0, 9, 0, 0], 'Product example 2'),
            ([[5]], [1], 'Single value'),
        ],
        53: [
            ([[-2, 1, -3, 4, -1, 2, 1, -5, 4]], 6, 'Maximum subarray example 1'),
            ([[1]], 1, 'Maximum subarray example 2'),
            ([[-2, -1]], -1, 'All-negative values'),
        ],
        207: [
            ([2, [[1, 0]]], True, 'Course Schedule example 1'),
            ([2, [[1, 0], [0, 1]]], False, 'Course Schedule example 2'),
            ([1, []], True, 'One course without prerequisites'),
        ],
        150: [
            ([['2', '1', '+', '3', '*']], 9, 'RPN example 1'),
            ([['4', '13', '5', '/', '+']], 6, 'RPN example 2'),
            ([['10', '6', '9', '3', '+', '-11', '*', '/', '*', '17', '+', '5', '+']], 22, 'RPN example 3'),
        ],
        3105: [
            ([[1, 4, 3, 3, 2]], 2, 'Monotonic subarray example 1'),
            ([[3, 3, 3, 3]], 1, 'Monotonic subarray example 2'),
            ([[3, 2, 1]], 3, 'Monotonic subarray example 3'),
        ],
        2747: [
            ([3, [[1, 3], [2, 6], [1, 5]], 5, [10, 11]], [1, 2], 'Zero servers example 1'),
            ([3, [[2, 4], [2, 1], [1, 2], [3, 1]], 2, [3, 4]], [0, 1], 'Zero servers example 2'),
            ([1, [], 1, [1]], [1], 'No server logs'),
        ],
        1267: [
            ([[[1, 0], [0, 1]]], 0, 'Communicating servers example 1'),
            ([[[1, 0], [1, 1]]], 3, 'Communicating servers example 2'),
            ([[[1, 1, 0, 0], [0, 0, 1, 0], [0, 0, 1, 0], [0, 0, 0, 1]]], 4, 'Communicating servers example 3'),
        ],
        3693: [
            ([4, [1, 2, 3, 4]], 13, 'Climbing stairs example 1'),
            ([4, [5, 1, 6, 2]], 11, 'Climbing stairs example 2'),
            ([3, [9, 8, 3]], 12, 'Climbing stairs example 3'),
        ],
        3789: [
            ([3, 2, 1, 3, 2], 3, 'Minimum cost example 1'),
            ([5, 4, 15, 2, 3], 22, 'Minimum cost example 2'),
            ([5, 4, 15, 0, 0], 0, 'No required items'),
        ],
        2914: [
            (['1001'], 2, 'Binary string example 1'),
            (['10'], 1, 'Binary string example 2'),
            (['0000'], 0, 'Binary string example 3'),
        ],
        205: [
            (['egg', 'add'], True, 'Isomorphic strings example 1'),
            (['foo', 'bar'], False, 'Isomorphic strings example 2'),
            (['paper', 'title'], True, 'Isomorphic strings example 3'),
        ],
        2243: [
            (['11111222223', 3], '135', 'Digit sum example 1'),
            (['00000000', 3], '000', 'Digit sum example 2'),
            (['1234', 2], '10', 'Digit sum reduction'),
        ],
        4113: [
            ([[3, 6, 4]], 5, 'Divisible sums example 1'),
            ([[6, 1, 2, 1, 2]], 12, 'Divisible sums example 2'),
            ([[3, 3, 4, 5]], -3, 'Divisible sums example 3'),
        ],
        4111: [
            ([[5, 3, 1, 2]], 6, 'Consistent subarrays example 1'),
            ([[1, 1, 1]], 6, 'Consistent subarrays example 2'),
            ([[0]], 1, 'Consistent subarrays example 3'),
        ],
        3894: [
            ([60], 'Red', 'Traffic signal example 1'),
            ([5], 'Invalid', 'Traffic signal example 2'),
            ([0], 'Green', 'Green signal boundary'),
        ],
        4155: [
            ([[2, 6, 3]], 4, 'AND equals GCD example 1'),
            ([[1, 3, 7]], 5, 'AND equals GCD example 2'),
            ([[4, 4, 4]], 6, 'AND equals GCD example 3'),
        ],
        4154: [
            (['abc', 'bac'], 2, 'Permutation difference example 1'),
            (['aab', 'aba'], 2, 'Permutation difference example 2'),
            (['abba', 'baab'], 4, 'Permutation difference example 3'),
        ],
        4153: [
            ([68, 2, 5, 9], 71, 'Reachable level example 1'),
            ([70, 2, 5, 12], 72, 'Reachable level example 2'),
            ([99, 1, 1, 1000], 100, 'Maximum level cap'),
        ],
        3842: [
            ([[10, 30, 20, 10]], [20, 30], 'Toggle bulbs example 1'),
            ([[100, 100]], [], 'Toggle bulbs example 2'),
            ([[2, 1, 2, 1, 2]], [2], 'Odd toggle count'),
        ],
        3964: [
            ([[0, 0, 0, 0]], 2, 'Minimum lights example 1'),
            ([[0, 0, 0, 2, 0]], 1, 'Minimum lights example 2'),
            ([[0]], 1, 'Single unlit road position'),
        ],
    }
    return examples[problem_id]


DESIGN_CASES = {
    304: [
        (
            {'operations': ['NumMatrix', 'sumRegion', 'sumRegion', 'sumRegion'], 'arguments': [[[[3, 0, 1, 4, 2], [5, 6, 3, 2, 1], [1, 2, 0, 1, 5], [4, 1, 0, 1, 7], [1, 0, 3, 0, 5]]], [2, 1, 4, 3], [1, 1, 2, 2], [1, 2, 2, 4]]},
            [None, 8, 11, 12],
            'Immutable 2D range sums',
        ),
        (
            {'operations': ['NumMatrix', 'sumRegion'], 'arguments': [[[[1, 2], [3, 4]]], [0, 0, 1, 1]]},
            [None, 10],
            'Full two-by-two matrix sum',
        ),
        (
            {'operations': ['NumMatrix', 'sumRegion'], 'arguments': [[[[5]]], [0, 0, 0, 0]]},
            [None, 5],
            'Single-cell matrix sum',
        ),
    ],
    303: [
        (
            {'operations': ['NumArray', 'sumRange', 'sumRange', 'sumRange'], 'arguments': [[[-2, 0, 3, -5, 2, -1]], [0, 2], [2, 5], [0, 5]]},
            [None, 1, -1, -3],
            'Immutable range sums',
        ),
        (
            {'operations': ['NumArray', 'sumRange'], 'arguments': [[[1, 2, 3]], [0, 2]]},
            [None, 6],
            'Entire array sum',
        ),
        (
            {'operations': ['NumArray', 'sumRange'], 'arguments': [[[5]], [0, 0]]},
            [None, 5],
            'Single-element range',
        ),
    ],
}


class Command(BaseCommand):
    help = 'Idempotently add verified Python templates and sample/hidden tests to supported problems'

    def handle(self, *args, **options):
        template_count = 0
        case_count = 0
        skipped = []

        for leetcode_id, config_data in PROBLEM_CONFIGS.items():
            problem = Problem.objects.filter(leetcode_id=leetcode_id).first()
            if problem is None:
                skipped.append(f'#{leetcode_id}: problem not in catalog')
                continue
            mode, class_name, function_name, parameters, tree_indexes, starter_code = config_data
            config = {
                'mode': mode,
                'class_name': class_name,
                'function_name': function_name,
                'parameters': parameters,
                'tree_argument_indexes': tree_indexes,
            }
            changed_fields = []
            if not problem.execution_config:
                problem.execution_config = config
                changed_fields.append('execution_config')
            if not problem.starter_code.strip():
                problem.starter_code = starter_code
                changed_fields.append('starter_code')
            if changed_fields:
                problem.save(update_fields=changed_fields)
            template_count += 1

            cases = DESIGN_CASES[leetcode_id] if leetcode_id in DESIGN_CASES else _function_cases(leetcode_id)
            for case_order, (input_data, expected_output, name) in enumerate(cases, start=1):
                case_type = ProblemTestCase.CaseType.SAMPLE if case_order <= 2 else ProblemTestCase.CaseType.HIDDEN
                _, created = ProblemTestCase.objects.get_or_create(
                    problem=problem,
                    order=case_order,
                    defaults={
                        'input_data': input_data,
                        'expected_output': expected_output,
                        'case_type': case_type,
                        'name': name,
                    },
                )
                case_count += int(created)

        self.stdout.write(self.style.SUCCESS(
            f'Configured {template_count} problem templates; created {case_count} test cases.'
        ))
        for item in skipped:
            self.stdout.write(self.style.WARNING(item))
