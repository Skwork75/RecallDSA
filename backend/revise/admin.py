from django.contrib import admin
from django.db.models import Count
from .models import (
    Assessment,
    AssessmentProblem,
    CodeSubmission,
    DSASheet,
    DSASheetProblem,
    Pattern,
    Problem,
    ProblemTestCase,
    Solved,
    UserProblem,
    UserSettings,
)


class ProblemTestCaseInline(admin.TabularInline):
    model = ProblemTestCase
    extra = 0

admin.site.register(Solved)
@admin.register(Pattern)
class PatternAdmin(admin.ModelAdmin):
    list_display = ('p_name', 'category', 'slug')
    prepopulated_fields = {'slug': ('p_name',)}
    search_fields = ('p_name', 'category')
@admin.register(Problem)
class ProblemAdmin(admin.ModelAdmin):
    list_display = ('title', 'leetcode_id', 'difficulty', 'execution_ready')
    search_fields = ('title', 'leetcode_id')
    inlines = [ProblemTestCaseInline]
    fields = ('title', 'slug', 'leetcode_id', 'link', 'difficulty', 'pattern', 'patterns', 'description', 'starter_code', 'execution_config')

    @admin.display(boolean=True, description='Ready to submit')
    def execution_ready(self, problem):
        counts = {
            case['case_type']: case['count']
            for case in ProblemTestCase.objects.filter(problem=problem).values('case_type').annotate(count=Count('id'))
        }
        config = problem.execution_config or {}
        return bool(
            problem.starter_code
            and config.get('mode') in ('function', 'design', 'stdio')
            and (config.get('function_name') or config.get('mode') in ('design', 'stdio'))
            and counts.get('sample', 0) >= 2
            and counts.get('hidden', 0) >= 1
        )
admin.site.register(UserProblem)
admin.site.register(DSASheet)
admin.site.register(DSASheetProblem)
admin.site.register(Assessment)
admin.site.register(AssessmentProblem)
admin.site.register(UserSettings)
admin.site.register(CodeSubmission)