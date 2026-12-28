from django.db import migrations, models
from django.utils.text import slugify


CATALOG = {
    'Arrays and Strings': [
        'Two Pointers', 'Sliding Window', 'Prefix Sum', "Kadane's Algorithm",
        'HashMap', 'HashSet', 'Frequency Counting', 'Sorting',
    ],
    'Searching': ['Binary Search', 'Binary Search on Answer'],
    'Linked Lists': ['Fast and Slow Pointers', 'Linked List Reversal', 'Merge Linked Lists', 'Dummy Node'],
    'Trees': ['Tree DFS', 'Tree BFS', 'Binary Search Tree', 'Tree Construction'],
    'Graphs': ['Graph DFS', 'Graph BFS', 'Topological Sort', 'Union Find', 'Shortest Path'],
    'Dynamic Programming': ['1D Dynamic Programming', '2D Dynamic Programming', 'Knapsack', 'Longest Common Subsequence', 'LIS'],
    'Other Important Patterns': [
        'Backtracking', 'Greedy', 'Heap / Priority Queue', 'Monotonic Stack',
        'Monotonic Queue', 'Intervals', 'Bit Manipulation', 'Trie',
    ],
}


def upgrade_patterns(apps, schema_editor):
    Pattern = apps.get_model('revise', 'Pattern')
    Problem = apps.get_model('revise', 'Problem')

    def unique_slug(pattern):
        base = slugify(pattern.p_name) or f'pattern-{pattern.pk}'
        slug = base
        counter = 1
        while Pattern.objects.filter(slug=slug).exclude(pk=pattern.pk).exists():
            slug = f'{base}-{counter}'
            counter += 1
        pattern.slug = slug
        pattern.save(update_fields=['slug'])

    for pattern in list(Pattern.objects.all().order_by('id')):
        duplicate = Pattern.objects.filter(p_name__iexact=pattern.p_name).exclude(pk=pattern.pk).first()
        if duplicate:
            for problem in Problem.objects.filter(pattern=duplicate):
                problem.pattern = pattern
                problem.save(update_fields=['pattern'])
            for problem in Problem.objects.filter(patterns=duplicate).distinct():
                problem.patterns.remove(duplicate)
                problem.patterns.add(pattern)
            duplicate.delete()

    for pattern in Pattern.objects.all().order_by('id'):
        unique_slug(pattern)


class Migration(migrations.Migration):
    dependencies = [
        ('revise', '0016_usersettings_leetcode_last_sync_attempt_at_and_more'),
    ]

    operations = [
        migrations.RunSQL(
            sql='DROP INDEX IF EXISTS revise_pattern_slug_42bfb5dd_like',
            reverse_sql=migrations.RunSQL.noop,
        ),
        migrations.AddField(
            model_name='pattern',
            name='category',
            field=models.CharField(blank=True, default='', max_length=100),
        ),
        migrations.AddField(
            model_name='pattern',
            name='description',
            field=models.TextField(blank=True, default=''),
        ),
        migrations.AddField(
            model_name='pattern',
            name='example_problem',
            field=models.CharField(blank=True, default='', max_length=255),
        ),
        migrations.AddField(
            model_name='pattern',
            name='explanation',
            field=models.TextField(blank=True, default=''),
        ),
        migrations.AddField(
            model_name='pattern',
            name='key_techniques',
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.AddField(
            model_name='pattern',
            name='slug',
            field=models.SlugField(blank=True, max_length=120, unique=False),
        ),
        migrations.AddField(
            model_name='pattern',
            name='when_to_use',
            field=models.TextField(blank=True, default=''),
        ),
        migrations.RunPython(upgrade_patterns, migrations.RunPython.noop),
        migrations.RunSQL(
            sql='DROP INDEX IF EXISTS revise_pattern_slug_42bfb5dd_like',
            reverse_sql=migrations.RunSQL.noop,
        ),
        migrations.RunSQL(
            sql='DROP INDEX IF EXISTS revise_pattern_slug_42bfb5dd_like',
            reverse_sql=migrations.RunSQL.noop,
        ),
        migrations.AddConstraint(
            model_name='pattern',
            constraint=models.UniqueConstraint(fields=('slug',), name='unique_pattern_slug'),
        ),
    ]
