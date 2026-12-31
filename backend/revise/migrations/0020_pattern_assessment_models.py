from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion
import django.utils.timezone


class Migration(migrations.Migration):
    dependencies = [
        ('revise', '0019_alter_codesubmission_status'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(model_name='assessment', name='selected_patterns', field=models.JSONField(blank=True, default=list)),
        migrations.AddField(model_name='assessment', name='difficulty', field=models.CharField(default='Mixed', max_length=10)),
        migrations.AddField(model_name='assessment', name='configuration', field=models.JSONField(blank=True, default=dict)),
        migrations.AddField(model_name='assessment', name='deadline', field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(model_name='assessmentproblem', name='display_order', field=models.PositiveSmallIntegerField(default=0)),
        migrations.AddField(model_name='assessmentproblem', name='draft_code', field=models.TextField(blank=True, default='')),
        migrations.AddField(model_name='assessmentproblem', name='time_spent_seconds', field=models.PositiveIntegerField(default=0)),
        migrations.AddField(model_name='assessmentproblem', name='submission_count', field=models.PositiveIntegerField(default=0)),
        migrations.AlterField(model_name='assessmentproblem', name='status', field=models.CharField(choices=[('not_visited', 'Not Visited'), ('visited', 'Visited'), ('attempted', 'Attempted'), ('accepted', 'Accepted'), ('unanswered', 'Unanswered'), ('solved', 'Solved'), ('missed', 'Missed')], default='not_visited', max_length=20)),
        migrations.CreateModel(
            name='AssessmentSubmission',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('source_code', models.TextField()),
                ('status', models.CharField(max_length=24)),
                ('runtime_ms', models.PositiveIntegerField(blank=True, null=True)),
                ('memory_kb', models.PositiveIntegerField(blank=True, null=True)),
                ('results', models.JSONField(blank=True, default=list)),
                ('created_at', models.DateTimeField(default=django.utils.timezone.now)),
                ('assessment', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='assessment_submissions', to='revise.assessment')),
                ('assessment_problem', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='submissions', to='revise.assessmentproblem')),
                ('problem', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to='revise.problem')),
                ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='assessment_submissions', to=settings.AUTH_USER_MODEL)),
            ],
            options={'ordering': ['-created_at']},
        ),
    ]
