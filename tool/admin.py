from django.contrib import admin

from .models import Activity, GeneratedFile, Generation, Script


@admin.register(Script)
class ScriptAdmin(admin.ModelAdmin):
    list_display = ("name", "language", "created_at")


@admin.register(Activity)
class ActivityAdmin(admin.ModelAdmin):
    list_display = ("title", "script", "params", "created_at")
    readonly_fields = ("id",)


class GeneratedFileInline(admin.TabularInline):
    model = GeneratedFile
    extra = 0
    readonly_fields = ("path", "file", "size", "is_key")
    can_delete = False


@admin.register(Generation)
class GenerationAdmin(admin.ModelAdmin):
    list_display = ("activity", "student_key", "subject", "seed", "status", "duration_seconds", "created_at")
    list_filter = ("activity", "status")
    readonly_fields = ("activity", "issuer", "subject", "seed", "student_key", "status", "log", "duration_seconds")
    inlines = [GeneratedFileInline]
