from django.contrib import admin
from .models import Assessment, AssessmentProblem, DSASheet, DSASheetProblem, Pattern, Problem, Solved, UserProblem, UserSettings

admin.site.register(Solved)
@admin.register(Pattern)
class PatternAdmin(admin.ModelAdmin):
    list_display = ('p_name', 'category', 'slug')
    prepopulated_fields = {'slug': ('p_name',)}
    search_fields = ('p_name', 'category')
admin.site.register(Problem)
admin.site.register(UserProblem)
admin.site.register(DSASheet)
admin.site.register(DSASheetProblem)
admin.site.register(Assessment)
admin.site.register(AssessmentProblem)
admin.site.register(UserSettings)