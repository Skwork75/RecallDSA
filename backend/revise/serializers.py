from .models import (
    Assessment,
    AssessmentProblem,
    AssessmentSubmission,
    CodeSubmission,
    Pattern,
    Problem,
    ProblemTestCase,
    Solved,
    UserProblem,
    UserProblemProgress,
    GlobalProblem,
    DSASheet,
    DSASheetProblem,
)
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.db.models import Count
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from rest_framework import serializers
from .models import UserSettings

User = get_user_model()


class PatternStrengthSerializer(serializers.Serializer):
    pattern_id = serializers.IntegerField()
    pattern_name = serializers.CharField()
    average_confidence = serializers.FloatField(allow_null=True)
    total_problems = serializers.IntegerField()
    trend = serializers.ChoiceField(choices=['improving', 'declining', 'steady'])


class PatternStrengthResponseSerializer(serializers.Serializer):
    patterns = PatternStrengthSerializer(many=True)
    strongest = PatternStrengthSerializer(many=True)
    weakest = PatternStrengthSerializer(many=True)
    summary = serializers.DictField()


class RecommendationProblemSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    title = serializers.CharField()
    difficulty = serializers.CharField()
    link = serializers.CharField()


class RecommendationSerializer(serializers.Serializer):
    type = serializers.ChoiceField(choices=['weak_pattern', 'overdue', 'declining', 'not_started'])
    title = serializers.CharField()
    description = serializers.CharField()
    priority = serializers.IntegerField()
    pattern_id = serializers.IntegerField(allow_null=True)
    pattern_name = serializers.CharField()
    problem_ids = serializers.ListField(child=serializers.IntegerField())
    problems = RecommendationProblemSerializer(many=True)
    action_label = serializers.CharField()


class ActivityHeatmapDaySerializer(serializers.Serializer):
    date = serializers.DateField()
    count = serializers.IntegerField()


class ConfidenceTrendDaySerializer(serializers.Serializer):
    date = serializers.DateField()
    average_confidence = serializers.FloatField(allow_null=True)
    review_count = serializers.IntegerField()


class UserSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ['id', 'username', 'email']


class UserProfileSerializer(serializers.ModelSerializer):
    date_joined = serializers.DateTimeField(read_only=True)

    class Meta:
        model = User
        fields = ['id', 'username', 'email', 'date_joined']

    def validate_email(self, value):
        if User.objects.filter(email__iexact=value).exclude(pk=self.instance.pk).exists():
            raise serializers.ValidationError('A user with this email address already exists.')
        return value


class UserSettingsSerializer(serializers.ModelSerializer):
    daily_problem_goal = serializers.IntegerField(min_value=1, max_value=50)
    assessment_time_limit = serializers.IntegerField(min_value=5, max_value=180)

    class Meta:
        model = UserSettings
        fields = [
            'daily_problem_goal',
            'assessment_day',
            'assessment_time_limit',
            'email_reminders',
            'reminder_time',
            'theme',
            'timezone',
            'leetcode_username',
            'leetcode_last_synced_at',
        ]
        read_only_fields = ['leetcode_username', 'leetcode_last_synced_at']

    def validate_timezone(self, value):
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise serializers.ValidationError('Enter a valid IANA timezone, such as America/New_York.')
        return value

    def validate_leetcode_username(self, value):
        if value and not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', value):
            raise serializers.ValidationError('Use only letters, numbers, underscores, or hyphens.')
        return value


class ChangePasswordSerializer(serializers.Serializer):
    current_password = serializers.CharField(write_only=True)
    new_password = serializers.CharField(write_only=True)

    def validate_new_password(self, value):
        validate_password(value, self.context['request'].user)
        return value


class RegisterSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, min_length=8)

    class Meta:
        model = User
        fields = ['id', 'username', 'email', 'password']

    def create(self, validated_data):
        return User.objects.create_user(**validated_data)


class SolvedSerializer(serializers.ModelSerializer):
    class Meta:
        model = Solved
        fields = '__all__'


class PatternSerializer(serializers.ModelSerializer):
    class Meta:
        model = Pattern
        fields = [
            'id', 'p_name', 'slug', 'category', 'description', 'explanation',
            'when_to_use', 'key_techniques', 'example_problem',
        ]


def _problem_patterns(problem):
    patterns = list(problem.patterns.all())
    if problem.pattern and problem.pattern_id not in {pattern.id for pattern in patterns}:
        patterns.append(problem.pattern)
    if patterns:
        return patterns

    category_names = {
        name.strip()
        for category in problem.sheets.values_list('category', flat=True)
        for name in (category or '').split(',')
        if name.strip()
    }
    for name in category_names:
        pattern = Pattern.objects.filter(p_name__iexact=name).first()
        if pattern:
            patterns.append(pattern)
    return patterns


class ProblemSerializer(serializers.ModelSerializer):
    pattern = PatternSerializer(read_only=True)
    patterns = serializers.SerializerMethodField()
    is_solved = serializers.SerializerMethodField()
    assessment_code_ready = serializers.SerializerMethodField()

    class Meta:
        model = Problem
        fields = ['id', 'slug', 'title', 'leetcode_id', 'link', 'difficulty', 'pattern', 'patterns', 'description', 'starter_code', 'execution_config', 'assessment_code_ready', 'is_solved', 'created_at']

    def get_is_solved(self, problem):
        if hasattr(problem, 'is_solved'):
            return bool(problem.is_solved)
        request = self.context.get('request')
        if not request or not request.user.is_authenticated:
            return False
        return UserProblem.objects.filter(user=request.user, problem=problem, solved=True).exists()

    def get_patterns(self, problem):
        return PatternSerializer(_problem_patterns(problem), many=True).data

    def get_assessment_code_ready(self, problem):
        config = problem.execution_config if isinstance(problem.execution_config, dict) else {}
        return bool(
            problem.starter_code.strip()
            and config.get('mode') in ('stdio', 'design', 'function')
            and problem.test_cases.exists()
        )


class SampleTestCaseSerializer(serializers.ModelSerializer):
    class Meta:
        model = ProblemTestCase
        fields = ['id', 'name', 'order', 'input_data', 'expected_output']


class ProblemEditorSerializer(serializers.ModelSerializer):
    samples = serializers.SerializerMethodField()
    submission_ready = serializers.SerializerMethodField()

    class Meta:
        model = Problem
        fields = [
            'id', 'slug', 'title', 'leetcode_id', 'difficulty', 'link',
            'description', 'starter_code', 'execution_config', 'samples',
            'submission_ready',
        ]

    def get_samples(self, problem):
        samples = problem.test_cases.filter(case_type=ProblemTestCase.CaseType.SAMPLE)
        return SampleTestCaseSerializer(samples, many=True).data

    def get_submission_ready(self, problem):
        cases = problem.test_cases.values('case_type').annotate(count=Count('id'))
        counts = {row['case_type']: row['count'] for row in cases}
        config = problem.execution_config or {}
        configured = (
            config.get('mode') == 'stdio'
            or config.get('mode') == 'design' and bool(config.get('class_name'))
            or config.get('mode') == 'function' and bool(config.get('function_name'))
        )
        return bool(
            problem.starter_code.strip()
            and configured
            and counts.get(ProblemTestCase.CaseType.SAMPLE, 0) >= 2
            and counts.get(ProblemTestCase.CaseType.HIDDEN, 0) >= 1
        )


class CodeSubmissionSerializer(serializers.ModelSerializer):
    class Meta:
        model = CodeSubmission
        fields = ['id', 'problem', 'mode', 'status', 'runtime_ms', 'memory_kb', 'results', 'created_at']


class UserProblemProgressSerializer(serializers.ModelSerializer):
    problem = ProblemSerializer(read_only=True)

    class Meta:
        model = UserProblemProgress
        fields = [
            'id',
            'problem',
            'is_tracked',
            'source',
            'notes',
            'easiness_factor',
            'interval',
            'repetition_number',
            'next_review_date',
            'confidence_rating',
            'last_reviewed_at',
            'created_at',
        ]


class GlobalProblemSerializer(serializers.ModelSerializer):
    pattern = PatternSerializer(read_only=True)

    class Meta:
        model = GlobalProblem
        fields = ['id', 'slug', 'title', 'leetcode_id', 'link', 'difficulty', 'pattern', 'description']


class UserProblemSerializer(serializers.ModelSerializer):
    problem = ProblemSerializer(read_only=True)

    class Meta:
        model = UserProblem
        fields = ['id', 'problem', 'solved', 'confidence', 'last_reviewed', 'next_revision', 'revision_count', 'interval', 'source']


class DSASheetSerializer(serializers.ModelSerializer):
    tracked_count = serializers.SerializerMethodField()
    total_problems = serializers.SerializerMethodField()
    progress = serializers.SerializerMethodField()

    class Meta:
        model = DSASheet
        fields = [
            'id', 'title', 'slug', 'description', 'author', 'total_problems',
            'cover_image_url', 'is_featured', 'source_type', 'owner', 'visibility',
            'is_owner', 'tracked_count', 'progress', 'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'slug', 'author', 'total_problems', 'owner', 'is_owner', 'tracked_count', 'progress', 'created_at', 'updated_at']

    is_owner = serializers.SerializerMethodField()

    def get_is_owner(self, sheet):
        request = self.context.get('request')
        return bool(request and request.user.is_authenticated and sheet.owner_id == request.user.id)

    def get_total_problems(self, sheet):
        if hasattr(sheet, 'sheet_problem_count'):
            return sheet.sheet_problem_count
        return sheet.problems.count()

    def get_tracked_count(self, sheet):
        if hasattr(sheet, 'sheet_tracked_count'):
            return sheet.sheet_tracked_count
        user = self.context.get('request').user if self.context.get('request') else None
        if not user or not user.is_authenticated:
            return 0
        return sheet.problems.filter(
            problem__sm2_progress__user=user,
            problem__sm2_progress__is_tracked=True,
        ).count()

    def get_progress(self, sheet):
        total = self.get_total_problems(sheet)
        tracked = self.get_tracked_count(sheet)
        return {'tracked': tracked, 'total': total}


class DSASheetProblemSerializer(serializers.ModelSerializer):
    problem = ProblemSerializer(read_only=True)
    is_tracked_by_user = serializers.BooleanField(read_only=True)

    class Meta:
        model = DSASheetProblem
        fields = ['id', 'sheet', 'problem', 'order', 'category', 'is_tracked_by_user']


class AssessmentSubmissionSerializer(serializers.ModelSerializer):
    class Meta:
        model = AssessmentSubmission
        fields = ['id', 'source_code', 'status', 'runtime_ms', 'memory_kb', 'results', 'created_at']


class AssessmentProblemSerializer(serializers.ModelSerializer):
    problem = ProblemSerializer(read_only=True)
    submissions = AssessmentSubmissionSerializer(many=True, read_only=True)

    class Meta:
        model = AssessmentProblem
        fields = ['id', 'problem', 'status', 'answered_at', 'display_order', 'draft_code', 'time_spent_seconds', 'submission_count', 'submissions']


class AssessmentSerializer(serializers.ModelSerializer):
    problems = AssessmentProblemSerializer(many=True, read_only=True)
    pattern_breakdown = serializers.SerializerMethodField()
    difficulty_breakdown = serializers.SerializerMethodField()
    accuracy_percentage = serializers.SerializerMethodField()
    accepted_count = serializers.SerializerMethodField()
    incorrect_count = serializers.SerializerMethodField()
    unattempted_count = serializers.SerializerMethodField()
    time_taken_seconds = serializers.SerializerMethodField()
    average_time_per_question = serializers.SerializerMethodField()

    class Meta:
        model = Assessment
        fields = [
            'id',
            'created_at',
            'time_limit_minutes',
            'status',
            'started_at',
            'completed_at',
            'score_percentage',
            'total_problems',
            'trigger_problem_count',
            'selected_patterns',
            'difficulty',
            'source_sheet',
            'configuration',
            'deadline',
            'problems',
            'pattern_breakdown',
            'difficulty_breakdown',
            'accuracy_percentage',
            'accepted_count',
            'incorrect_count',
            'unattempted_count',
            'time_taken_seconds',
            'average_time_per_question',
        ]
        read_only_fields = ['source_sheet']

    def get_pattern_breakdown(self, assessment):
        breakdown = {}
        for entry in assessment.problems.all():
            patterns = _problem_patterns(entry.problem)
            if not patterns:
                patterns = [None]
            for pattern in patterns:
                name = pattern.p_name if pattern else 'Uncategorized'
                totals = breakdown.setdefault(name, {'name': name, 'accepted': 0, 'attempted': 0, 'total': 0})
                totals['total'] += 1
                totals['accepted'] += int(entry.status in ('accepted', 'solved'))
                totals['attempted'] += int(entry.submission_count > 0 or entry.status in ('solved', 'missed', 'attempted'))
        return list(breakdown.values())

    def get_difficulty_breakdown(self, assessment):
        breakdown = {}
        for entry in assessment.problems.all():
            difficulty = entry.problem.difficulty or 'Unspecified'
            totals = breakdown.setdefault(difficulty, {'difficulty': difficulty, 'accepted': 0, 'attempted': 0, 'total': 0})
            totals['total'] += 1
            totals['accepted'] += int(entry.status in ('accepted', 'solved'))
            totals['attempted'] += int(entry.submission_count > 0 or entry.status in ('solved', 'missed', 'attempted'))
        return [breakdown[level] for level in ('Easy', 'Medium', 'Hard', 'Unspecified') if level in breakdown]

    def get_accepted_count(self, assessment):
        return sum(
            entry.status in ('accepted', 'solved')
            for entry in assessment.problems.all()
        )

    def get_incorrect_count(self, assessment):
        return sum(
            entry.status == 'missed'
            or entry.submission_count > 0 and entry.status not in ('accepted', 'solved')
            for entry in assessment.problems.all()
        )

    def get_unattempted_count(self, assessment):
        return sum(
            entry.status in ('not_visited', 'visited', 'unanswered', 'unattempted')
            for entry in assessment.problems.all()
        )

    def get_accuracy_percentage(self, assessment):
        attempted = sum(
            entry.submission_count > 0 or entry.status in ('solved', 'missed', 'attempted')
            for entry in assessment.problems.all()
        )
        accepted = self.get_accepted_count(assessment)
        return round(accepted * 100 / attempted) if attempted else 0

    def get_time_taken_seconds(self, assessment):
        if assessment.status == 'completed' and assessment.completed_at and assessment.started_at:
            return max(0, int((assessment.completed_at - assessment.started_at).total_seconds()))
        return sum(entry.time_spent_seconds for entry in assessment.problems.all())

    def get_average_time_per_question(self, assessment):
        total = self.get_time_taken_seconds(assessment)
        count = assessment.total_problems or assessment.problems.count()
        return round(total / count) if count else 0
