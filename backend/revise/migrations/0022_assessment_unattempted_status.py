from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('revise', '0021_alter_assessmentproblem_status_and_more'),
    ]

    operations = [
        migrations.AlterField(
            model_name='assessmentproblem',
            name='status',
            field=models.CharField(
                choices=[
                    ('not_visited', 'Not Visited'),
                    ('visited', 'Visited'),
                    ('attempted', 'Attempted'),
                    ('accepted', 'Accepted'),
                    ('unattempted', 'Unattempted'),
                    ('unanswered', 'Unanswered'),
                    ('solved', 'Solved'),
                    ('missed', 'Missed'),
                ],
                default='not_visited',
                max_length=20,
            ),
        ),
    ]
