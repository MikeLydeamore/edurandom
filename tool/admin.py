from django.contrib import admin

from .models import Activity, FileSet, GeneratedFile, Generation, Script, Variant, VariantFile


@admin.register(Script)
class ScriptAdmin(admin.ModelAdmin):
    list_display = ("name", "language", "created_at")


@admin.register(Activity)
class ActivityAdmin(admin.ModelAdmin):
    list_display = ("title", "script", "file_set", "params", "created_at")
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


class VariantInline(admin.TabularInline):
    model = Variant
    extra = 0
    readonly_fields = ("name", "position")
    can_delete = False


@admin.register(FileSet)
class FileSetAdmin(admin.ModelAdmin):
    list_display = ("name", "owner", "created_at")
    inlines = [VariantInline]


class VariantFileInline(admin.TabularInline):
    model = VariantFile
    extra = 0
    readonly_fields = ("path", "file", "size", "is_key")
    can_delete = False


@admin.register(Variant)
class VariantAdmin(admin.ModelAdmin):
    list_display = ("name", "file_set", "position")
    inlines = [VariantFileInline]
