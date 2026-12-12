import json
from pathlib import Path

from django import forms
from django.conf import settings

from .models import Activity, Script
from .packages import detect, invalid_names

MAX_SCRIPT_BYTES = 1024 * 1024


class ScriptForm(forms.ModelForm):
    class Meta:
        model = Script
        fields = ["name", "language", "source", "packages", "description"]
        labels = {"source": "Script file"}
        widgets = {"description": forms.Textarea(attrs={"rows": 3})}

    def clean(self):
        cleaned = super().clean()
        source, language = cleaned.get("source"), cleaned.get("language")
        if not source or not language:
            return cleaned
        expected = Script.EXTENSIONS[language]
        if Path(source.name).suffix.lower() != expected:
            self.add_error("source", f"A {dict(Script.LANGUAGES)[language]} script should be a {expected} file.")
            return cleaned
        if source.size > MAX_SCRIPT_BYTES:
            self.add_error("source", "Scripts can be at most 1 MB.")
            return cleaned
        text = source.read().decode("utf-8", "replace")
        source.seek(0)
        marker = "def generate" if language == Script.LANGUAGE_PYTHON else "generate"
        if marker not in text:
            self.add_error("source", "The script must define a function called generate(seed, student, params, outdir).")
            return cleaned
        names = [p for p in (cleaned.get("packages") or "").replace(",", " ").split() if p]
        if not names:
            names = detect(language, text)
        _check_packages(self, language, names)
        cleaned["packages"] = " ".join(names)
        return cleaned


def _check_packages(form, language, names):
    bad = invalid_names(language, names)
    if bad:
        form.add_error("packages", f"These don't look like package names: {', '.join(bad)}.")
    elif len(names) > settings.EDURANDOM_MAX_PACKAGES_PER_SCRIPT:
        form.add_error("packages", f"A script can list at most {settings.EDURANDOM_MAX_PACKAGES_PER_SCRIPT} packages.")


class PackagesForm(forms.ModelForm):
    """Change the packages of an uploaded script."""

    class Meta:
        model = Script
        fields = ["packages"]
        labels = {"packages": "Packages"}

    def clean_packages(self):
        names = [p for p in (self.cleaned_data.get("packages") or "").replace(",", " ").split() if p]
        _check_packages(self, self.instance.language, names)
        return " ".join(names)


class ParamsField(forms.CharField):
    """Activity parameters, typed as JSON, e.g. {"n": 100}."""

    def __init__(self, **kwargs):
        kwargs.setdefault("required", False)
        kwargs.setdefault("widget", forms.Textarea(attrs={"rows": 3, "placeholder": '{"n": 100}'}))
        super().__init__(**kwargs)

    def prepare_value(self, value):
        if isinstance(value, dict):
            return json.dumps(value)
        return value

    def to_python(self, value):
        value = (value or "").strip()
        if not value:
            return {}
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError as exc:
            raise forms.ValidationError(f"Not valid JSON: {exc.msg}.") from exc
        if not isinstance(parsed, dict):
            raise forms.ValidationError('Parameters must be a JSON object, like {"n": 100}.')
        return parsed


class ActivityForm(forms.ModelForm):
    params = ParamsField(
        label="Parameters",
        help_text='Passed to generate() as params. JSON, for example {"n": 100}. Leave empty for none.',
    )

    class Meta:
        model = Activity
        fields = ["title", "script", "params"]

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        if user is not None:
            self.fields["script"].queryset = Script.objects.filter(owner=user).order_by("name")


class PreviewForm(forms.Form):
    seed = forms.IntegerField(min_value=0, max_value=2**31 - 1, initial=1, help_text="Any whole number.")
