from django.db import models
from django.contrib.auth import get_user_model
from django.utils import timezone
from django.utils.text import slugify


class Solved(models.Model):
    q_id = models.IntegerField()
    q_name = models.CharField(default=str(q_id))
    q_link = models.TextField()

    def __str__(self):
        return self.q_name


class Pattern(models.Model):
    p_name = models.CharField(max_length=100)
    slug = models.SlugField(max_length=120, unique=False, blank=True)
    category = models.CharField(max_length=100, blank=True, default='')
    description = models.TextField(blank=True, default='')
    explanation = models.TextField(blank=True, default='')
    when_to_use = models.TextField(blank=True, default='')
    key_techniques = models.JSONField(blank=True, default=list)
    example_problem = models.CharField(max_length=255, blank=True, default='')

    def save(self, *args, **kwargs):
        if not self.slug:
            base_slug = slugify(self.p_name) or 'dsa-pattern'
            unique_slug = base_slug
            counter = 1
            while Pattern.objects.filter(slug=unique_slug).exclude(pk=self.pk).exists():
                unique_slug = f'{base_slug}-{counter}'
                counter += 1
            self.slug = unique_slug
        super().save(*args, **kwargs)

    def __str__(self):
        return self.p_name

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['slug'], name='unique_pattern_slug'),
        ]


class Problem(models.Model):
    DIFFICULTY_CHOICES = [
        ('Easy', 'Easy'),
        ('Medium', 'Medium'),
        ('Hard', 'Hard'),
    ]

    title = models.CharField(max_length=255)
    slug = models.SlugField(max_length=255, unique=True, blank=True)
    leetcode_id = models.PositiveIntegerField(unique=True)
    link = models.URLField()
    difficulty = models.CharField(max_length=10, choices=DIFFICULTY_CHOICES, blank=True, default='')
    pattern = models.ForeignKey(Pattern, on_delete=models.PROTECT, related_name='problems', null=True, blank=True)
    patterns = models.ManyToManyField(Pattern, related_name='problem_memberships', blank=True)
    description = models.TextField(blank=True, default='')
    starter_code = models.TextField(blank=True, default='')
    execution_config = models.JSONField(blank=True, default=dict)
    created_at = models.DateTimeField(default=timezone.now)

    def save(self, *args, **kwargs):
        if not self.slug:
            base_slug = slugify(self.title)
            if not base_slug:
                base_slug = f'problem-{self.leetcode_id}'
            unique_slug = base_slug
            counter = 1
            while Problem.objects.filter(slug=unique_slug).exclude(pk=self.pk).exists():
                unique_slug = f'{base_slug}-{counter}'
                counter += 1
            self.slug = unique_slug
        super().save(*args, **kwargs)

    def __str__(self):
        return self.title


class ProblemTestCase(models.Model):
    class CaseType(models.TextChoices):
        SAMPLE = 'sample', 'Sample'
        HIDDEN = 'hidden', 'Hidden'

    problem = models.ForeignKey(Problem, on_delete=models.CASCADE, related_name='test_cases')
    input_data = models.JSONField()
    expected_output = models.JSONField()
    case_type = models.CharField(max_length=10, choices=CaseType.choices)
    order = models.PositiveSmallIntegerField()
    name = models.CharField(max_length=100, blank=True, default='')
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['order', 'id']
        constraints = [
            models.UniqueConstraint(fields=['problem', 'order'], name='unique_problem_test_case_order'),
        ]

    @property
    def is_hidden(self):
        return self.case_type == self.CaseType.HIDDEN


class GlobalProblem(Problem):
    class Meta:
        proxy = True
        verbose_name = 'global problem'
        verbose_name_plural = 'global problems'


class UserProblem(models.Model):
    SOURCE_CHOICES = [
        ('manual', 'manual'),
        ('import', 'import'),
    ]

    user = models.ForeignKey(get_user_model(), on_delete=models.CASCADE, related_name='problem_progress')
    problem = models.ForeignKey(Problem, on_delete=models.CASCADE, related_name='user_progress')
    solved = models.BooleanField(default=False)
    confidence = models.PositiveSmallIntegerField(null=True, blank=True)
    interval = models.PositiveIntegerField(default=0)
    last_reviewed = models.DateTimeField(null=True, blank=True)
    next_revision = models.DateTimeField(null=True, blank=True)
    revision_count = models.PositiveIntegerField(default=0)
    source = models.CharField(max_length=20, choices=SOURCE_CHOICES, default='manual')
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['user', 'problem'], name='unique_user_problem'),
        ]

    def __str__(self):
        return f'{self.user} - {self.problem}'


class CodeSubmission(models.Model):
    class Status(models.TextChoices):
        ACCEPTED = 'accepted', 'Accepted'
        SAMPLES_PASSED = 'samples_passed', 'Samples Passed'
        EXECUTED = 'executed', 'Executed'
        WRONG_ANSWER = 'wrong_answer', 'Wrong Answer'
        SYNTAX_ERROR = 'syntax_error', 'Syntax Error'
        RUNTIME_ERROR = 'runtime_error', 'Runtime Error'
        TIME_LIMIT_EXCEEDED = 'time_limit_exceeded', 'Time Limit Exceeded'
        MEMORY_LIMIT_EXCEEDED = 'memory_limit_exceeded', 'Memory Limit Exceeded'
        EXECUTION_ERROR = 'execution_error', 'Execution Error'

    class Mode(models.TextChoices):
        RUN = 'run', 'Run samples'
        CUSTOM = 'custom', 'Custom input'
        SUBMIT = 'submit', 'Submit'

    user = models.ForeignKey(get_user_model(), on_delete=models.CASCADE, related_name='code_submissions')
    problem = models.ForeignKey(Problem, on_delete=models.CASCADE, related_name='code_submissions')
    source_code = models.TextField()
    mode = models.CharField(max_length=10, choices=Mode.choices)
    status = models.CharField(max_length=24, choices=Status.choices)
    runtime_ms = models.PositiveIntegerField(null=True, blank=True)
    memory_kb = models.PositiveIntegerField(null=True, blank=True)
    results = models.JSONField(blank=True, default=list)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['user', 'problem', '-created_at'], name='code_sub_user_prob_idx'),
        ]

    def __str__(self):
        return f'{self.user} - {self.problem} ({self.status})'


class UserProblemProgress(models.Model):
    SOURCE_CHOICES = [
        ('manual', 'Manual'),
        ('leetcode_sync', 'LeetCode sync'),
        ('sheet', 'DSA sheet'),
        ('image_import', 'Image import'),
    ]

    user = models.ForeignKey(get_user_model(), on_delete=models.CASCADE, related_name='sm2_progress')
    problem = models.ForeignKey(Problem, on_delete=models.CASCADE, related_name='sm2_progress')
    is_tracked = models.BooleanField(default=True)
    source = models.CharField(max_length=20, choices=SOURCE_CHOICES, default='manual')
    notes = models.TextField(blank=True, default='')
    easiness_factor = models.FloatField(default=2.5)
    interval = models.PositiveIntegerField(default=0)
    repetition_number = models.PositiveIntegerField(default=0)
    next_review_date = models.DateTimeField(null=True, blank=True)
    confidence_rating = models.PositiveSmallIntegerField(default=0)
    last_reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['user', 'problem'], name='unique_sm2_user_problem'),
        ]
        ordering = ['next_review_date', '-confidence_rating']

    def __str__(self):
        return f'{self.user} - {self.problem} ({self.confidence_rating}/5)'


class DSASheet(models.Model):
    class SourceType(models.TextChoices):
        CURATED = 'curated', 'Curated'
        USER_UPLOADED = 'user_uploaded', 'User uploaded'

    class Visibility(models.TextChoices):
        PRIVATE = 'private', 'Private'
        PUBLIC = 'public', 'Public'

    title = models.CharField(max_length=255)
    slug = models.SlugField(max_length=255, unique=True, blank=True)
    description = models.TextField(blank=True, default='')
    author = models.CharField(max_length=255, blank=True, default='')
    source_type = models.CharField(max_length=20, choices=SourceType.choices, default=SourceType.CURATED)
    owner = models.ForeignKey(
        get_user_model(),
        on_delete=models.CASCADE,
        related_name='dsa_sheets',
        null=True,
        blank=True,
    )
    visibility = models.CharField(max_length=10, choices=Visibility.choices, default=Visibility.PUBLIC)
    total_problems = models.PositiveIntegerField(default=0)
    cover_image_url = models.URLField(blank=True, default='')
    is_featured = models.BooleanField(default=False)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    def save(self, *args, **kwargs):
        if not self.slug:
            base_slug = slugify(self.title) or 'dsa-sheet'
            self.slug = base_slug
            suffix = 1
            while DSASheet.objects.filter(slug=self.slug).exclude(pk=self.pk).exists():
                self.slug = f'{base_slug}-{suffix}'
                suffix += 1
        super().save(*args, **kwargs)

    def __str__(self):
        return self.title


class DSASheetProblem(models.Model):
    sheet = models.ForeignKey(DSASheet, on_delete=models.CASCADE, related_name='problems')
    problem = models.ForeignKey(Problem, on_delete=models.CASCADE, related_name='sheets')
    order = models.PositiveIntegerField(default=0)
    category = models.CharField(max_length=255, blank=True, default='')
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['sheet', 'problem'], name='unique_sheet_problem'),
        ]
        ordering = ['order', 'id']

    def __str__(self):
        return f'{self.sheet} - {self.problem}'


class ReviewEvent(models.Model):
    user = models.ForeignKey(get_user_model(), on_delete=models.CASCADE, related_name='review_events')
    problem = models.ForeignKey(Problem, on_delete=models.CASCADE, related_name='review_events')
    confidence = models.PositiveSmallIntegerField()
    scheduled_for = models.DateTimeField(null=True, blank=True)
    reviewed_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['reviewed_at']
        indexes = [
            models.Index(fields=['user', 'reviewed_at'], name='review_user_reviewed_idx'),
            models.Index(fields=['user', 'scheduled_for'], name='review_user_due_idx'),
        ]

    def __str__(self):
        return f'{self.user} - {self.problem} ({self.confidence}/5)'


class Assessment(models.Model):
    STATUS_CHOICES = [
        ('scheduled', 'Scheduled'),
        ('in_progress', 'In progress'),
        ('completed', 'Completed'),
    ]

    user = models.ForeignKey(get_user_model(), on_delete=models.CASCADE, related_name='assessments')
    created_at = models.DateTimeField(default=timezone.now)
    time_limit_minutes = models.PositiveSmallIntegerField(default=20)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='scheduled')
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    score_percentage = models.PositiveSmallIntegerField(null=True, blank=True)
    total_problems = models.PositiveSmallIntegerField(default=0)
    trigger_problem_count = models.PositiveIntegerField(null=True, blank=True)
    selected_patterns = models.JSONField(blank=True, default=list)
    difficulty = models.CharField(max_length=10, default='Mixed')
    configuration = models.JSONField(blank=True, default=dict)
    deadline = models.DateTimeField(null=True, blank=True)
    source_sheet = models.ForeignKey(
        DSASheet,
        on_delete=models.SET_NULL,
        related_name='assessments',
        null=True,
        blank=True,
    )

    class Meta:
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(
                fields=['user', 'trigger_problem_count'],
                name='unique_user_assessment_milestone',
            ),
        ]

    def __str__(self):
        if self.trigger_problem_count:
            return f'{self.user} - {self.trigger_problem_count}-problem assessment'
        return f'{self.user} - weekly assessment ({self.created_at:%Y-%m-%d})'


class AssessmentProblem(models.Model):
    STATUS_CHOICES = [
        ('not_visited', 'Not Visited'),
        ('visited', 'Visited'),
        ('attempted', 'Attempted'),
        ('accepted', 'Accepted'),
        ('unattempted', 'Unattempted'),
        ('unanswered', 'Unanswered'),
        ('solved', 'Solved'),
        ('missed', 'Missed'),
    ]

    assessment = models.ForeignKey(Assessment, on_delete=models.CASCADE, related_name='problems')
    problem = models.ForeignKey(Problem, on_delete=models.CASCADE, related_name='assessment_entries')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='unanswered')
    answered_at = models.DateTimeField(null=True, blank=True)
    display_order = models.PositiveSmallIntegerField(default=0)
    draft_code = models.TextField(blank=True, default='')
    time_spent_seconds = models.PositiveIntegerField(default=0)
    submission_count = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['assessment', 'problem'], name='unique_assessment_problem'),
        ]
        ordering = ['id']

    def __str__(self):
        return f'{self.assessment} - {self.problem} ({self.status})'


class AssessmentSubmission(models.Model):
    assessment = models.ForeignKey(Assessment, on_delete=models.CASCADE, related_name='assessment_submissions')
    assessment_problem = models.ForeignKey(AssessmentProblem, on_delete=models.CASCADE, related_name='submissions')
    user = models.ForeignKey(get_user_model(), on_delete=models.CASCADE, related_name='assessment_submissions')
    problem = models.ForeignKey(Problem, on_delete=models.CASCADE, related_name='assessment_submissions')
    source_code = models.TextField()
    status = models.CharField(max_length=24)
    runtime_ms = models.PositiveIntegerField(null=True, blank=True)
    memory_kb = models.PositiveIntegerField(null=True, blank=True)
    results = models.JSONField(blank=True, default=list)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['-created_at']


class UserSettings(models.Model):
    WEEKDAY_CHOICES = [
        ('monday', 'Monday'),
        ('tuesday', 'Tuesday'),
        ('wednesday', 'Wednesday'),
        ('thursday', 'Thursday'),
        ('friday', 'Friday'),
        ('saturday', 'Saturday'),
        ('sunday', 'Sunday'),
    ]
    THEME_CHOICES = [
        ('light', 'Light'),
        ('dark', 'Dark'),
    ]

    user = models.OneToOneField(get_user_model(), on_delete=models.CASCADE, related_name='settings')
    daily_problem_goal = models.PositiveSmallIntegerField(default=3)
    assessment_day = models.CharField(max_length=9, choices=WEEKDAY_CHOICES, default='sunday')
    assessment_time_limit = models.PositiveSmallIntegerField(default=20)
    email_reminders = models.BooleanField(default=True)
    reminder_time = models.TimeField(default='09:00')
    theme = models.CharField(max_length=5, choices=THEME_CHOICES, default='light')
    timezone = models.CharField(max_length=64, default='UTC')
    leetcode_username = models.CharField(max_length=100, blank=True, default='')
    leetcode_last_synced_at = models.DateTimeField(null=True, blank=True)
    leetcode_sync_lock_token = models.CharField(max_length=36, blank=True, default='')
    leetcode_sync_lock_until = models.DateTimeField(null=True, blank=True)
    leetcode_last_sync_attempt_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f'{self.user} settings'


class LeetCodeSyncedProblem(models.Model):
    user = models.ForeignKey(get_user_model(), on_delete=models.CASCADE, related_name='leetcode_synced_problems')
    problem = models.ForeignKey(Problem, on_delete=models.CASCADE, related_name='leetcode_sync_entries')
    title_slug = models.SlugField(max_length=255)
    accepted_at = models.DateTimeField()
    synced_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['-accepted_at', 'problem_id']
        constraints = [
            models.UniqueConstraint(fields=['user', 'problem'], name='unique_leetcode_synced_user_problem'),
        ]

    def __str__(self):
        return f'{self.user} - {self.problem} ({self.accepted_at})'
