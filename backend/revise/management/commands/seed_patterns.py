from django.core.management.base import BaseCommand
from django.utils.text import slugify

from revise.models import Pattern


CATALOG = {
    'Arrays and Strings': ['Two Pointers', 'Sliding Window', 'Prefix Sum', "Kadane's Algorithm", 'HashMap', 'HashSet', 'Frequency Counting', 'Sorting'],
    'Searching': ['Binary Search', 'Binary Search on Answer'],
    'Linked Lists': ['Fast and Slow Pointers', 'Linked List Reversal', 'Merge Linked Lists', 'Dummy Node'],
    'Trees': ['Tree DFS', 'Tree BFS', 'Binary Search Tree', 'Tree Construction'],
    'Graphs': ['Graph DFS', 'Graph BFS', 'Topological Sort', 'Union Find', 'Shortest Path'],
    'Dynamic Programming': ['1D Dynamic Programming', '2D Dynamic Programming', 'Knapsack', 'Longest Common Subsequence', 'LIS'],
    'Other Important Patterns': ['Backtracking', 'Greedy', 'Heap / Priority Queue', 'Monotonic Stack', 'Monotonic Queue', 'Intervals', 'Bit Manipulation', 'Trie'],
}


class Command(BaseCommand):
    help = 'Seed the curated DSA pattern catalog'

    def handle(self, *args, **options):
        created_count = 0
        for category, names in CATALOG.items():
            for name in names:
                pattern, created = Pattern.objects.get_or_create(
                    p_name=name,
                    defaults={
                        'category': category,
                        'slug': slugify(name),
                        'description': 'A reusable problem-solving pattern for recognizing and solving related DSA problems.',
                        'explanation': f'Use {name} when the problem structure matches this pattern.',
                        'when_to_use': 'Use this pattern when the problem constraints and input structure match the pattern characteristics.',
                        'key_techniques': ['Identify the pattern first', 'State the invariant or recurrence', 'Validate with edge cases'],
                    },
                )
                if not created:
                    pattern.category = category
                    pattern.description = pattern.description or 'A reusable problem-solving pattern for recognizing and solving related DSA problems.'
                    pattern.explanation = pattern.explanation or f'Use {name} when the problem structure matches this pattern.'
                    pattern.when_to_use = pattern.when_to_use or 'Use this pattern when the problem constraints and input structure match the pattern characteristics.'
                    pattern.key_techniques = pattern.key_techniques or ['Identify the pattern first', 'State the invariant or recurrence', 'Validate with edge cases']
                    pattern.save(update_fields=['category', 'description', 'explanation', 'when_to_use', 'key_techniques'])
                created_count += int(created)
        self.stdout.write(self.style.SUCCESS(f'Seeded DSA patterns ({created_count} created).'))
