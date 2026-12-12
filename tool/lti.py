"""LTI 1.3 endpoints: what Moodle talks to.

The flow for a student clicking an edurandom activity in Moodle:

1. Moodle POSTs to /lti/login/ (OIDC login initiation). We redirect the
   browser back to Moodle's auth endpoint with a nonce and state.
2. Moodle POSTs a signed id_token to /lti/launch/. pylti1p3 checks the
   signature against Moodle's public keys, the nonce, the state and the
   deployment.
3. We read the activity id (a custom parameter Moodle stores on the
   activity), derive the student's seed, generate their files if they don't
   exist yet, and redirect to their download page.

Other endpoints: /lti/jwks/ publishes our public key, /lti/register/ handles
Moodle's Dynamic Registration, and /lti/deep-link/ returns the activity a
teacher picked in Moodle's "Select content" dialog.
"""

import logging

from allauth.account.models import EmailAddress
from django.core import signing
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.http import HttpResponse, HttpResponseBadRequest, JsonResponse
from django.shortcuts import redirect, render
from django.templatetags.static import static
from django.urls import reverse
from django.views.decorators.clickjacking import xframe_options_exempt
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from pylti1p3.contrib.django import DjangoCacheDataStorage, DjangoDbToolConf, DjangoMessageLaunch, DjangoOIDCLogin
from pylti1p3.contrib.django.lti1p3_tool_config.dynamic_registration import DjangoDynamicRegistration
from pylti1p3.deep_link_resource import DeepLinkResource
from pylti1p3.exception import LtiException

from .models import Activity, Generation
from .runner import run_generation
from .seeds import derive_seed, student_key

logger = logging.getLogger(__name__)

CUSTOM_CLAIM = "https://purl.imsglobal.org/spec/lti/claim/custom"
NRPS_SCOPE = "https://purl.imsglobal.org/spec/lti-nrps/scope/contextmembership.readonly"


def _message_launch(request):
    return DjangoMessageLaunch(request, DjangoDbToolConf(), launch_data_storage=DjangoCacheDataStorage())


def _is_instructor(message_launch) -> bool:
    return bool(
        message_launch.check_teacher_access()
        or message_launch.check_teaching_assistant_access()
        or message_launch.check_staff_access()
    )


def _error(request, message, status=400):
    return render(request, "tool/error.html", {"message": message}, status=status)


@csrf_exempt
@xframe_options_exempt
def login(request):
    target_link_uri = request.POST.get("target_link_uri") or request.GET.get("target_link_uri")
    if not target_link_uri:
        return HttpResponseBadRequest("Missing target_link_uri")
    oidc_login = DjangoOIDCLogin(request, DjangoDbToolConf(), launch_data_storage=DjangoCacheDataStorage())
    try:
        return oidc_login.enable_check_cookies().redirect(target_link_uri)
    except LtiException as exc:
        logger.warning("LTI login failed: %s", exc)
        return _error(request, f"This Moodle site is not registered with edurandom ({exc}).")


@csrf_exempt
@xframe_options_exempt
@require_POST
def launch(request):
    message_launch = _message_launch(request)
    try:
        data = message_launch.get_launch_data()
    except LtiException as exc:
        logger.warning("LTI launch failed validation: %s", exc)
        return _error(request, f"The launch from your LMS could not be verified ({exc}).")

    if message_launch.is_deep_link_launch():
        if not _is_instructor(message_launch):
            return _error(request, "Only teachers can choose an edurandom activity.", status=403)
        email = (data.get("email") or "").strip()
        return render(
            request,
            "tool/deep_link.html",
            {
                "launch_id": message_launch.get_launch_id(),
                "email": email,
                "activities": _activities_for_email(email),
            },
        )

    if not message_launch.is_resource_launch():
        return _error(request, "edurandom does not support this kind of LTI launch yet.")

    activity_id = (data.get(CUSTOM_CLAIM) or {}).get("activity", "")
    try:
        activity = Activity.objects.select_related("script", "file_set").get(pk=activity_id)
    except (Activity.DoesNotExist, ValidationError, ValueError):
        return _error(
            request,
            "This link isn't connected to an edurandom activity. Ask your teacher to edit the Moodle "
            "activity and use \"Select content\" to choose one.",
            status=404,
        )

    if _is_instructor(message_launch):
        # Teachers don't need a dataset of their own: take them to the class
        # page. They can preview sample data on the edurandom site.
        Generation.objects.filter(activity=activity, issuer=data["iss"], subject=data["sub"]).update(
            is_instructor=True
        )
        token = signing.dumps({"a": str(activity.pk)}, salt="class")
        return redirect("class", token=token)

    issuer, subject = data["iss"], data["sub"]
    generation = _get_or_create_generation(activity, issuer, subject)
    name = _launch_name(data)
    if name and name != generation.student_name:
        Generation.objects.filter(pk=generation.pk).update(student_name=name)
        generation.student_name = name
    if generation.status == Generation.FAILED:
        # Try again on the next open, in case the teacher has fixed the script.
        Generation.objects.filter(pk=generation.pk, status=Generation.FAILED).update(status=Generation.PENDING)
        generation.status = Generation.PENDING
    if generation.status == Generation.PENDING and activity.file_set_id:
        # Handing out a ready-made file is instant, so do it now. Running a
        # script takes a while: the page shows a spinner and starts the run.
        generation = run_generation(generation)

    token = signing.dumps({"g": generation.pk, "i": False}, salt="generation")
    return redirect("generation", token=token)


def _activities_for_email(email):
    """Activities owned by the edurandom account with this verified email.

    The picker shows only these. Any other activity can still be chosen by
    pasting its code (its id), which only its owner can see.
    """
    if not email:
        return Activity.objects.none()
    owners = EmailAddress.objects.filter(email__iexact=email, verified=True).values("user_id")
    return Activity.objects.filter(owner__in=owners).select_related("script", "file_set").order_by("-created_at")


def _launch_name(data) -> str:
    """The launcher's name, if Moodle shares it ("Share launcher's name with tool")."""
    name = data.get("name") or " ".join(p for p in (data.get("given_name"), data.get("family_name")) if p)
    return (name or "").strip()[:255]


def _get_or_create_generation(activity, issuer, subject):
    lookup = {"activity": activity, "issuer": issuer, "subject": subject}
    try:
        generation, _ = Generation.objects.get_or_create(
            **lookup,
            defaults={
                "seed": derive_seed(activity.secret, issuer, subject),
                "student_key": student_key(issuer, subject),
            },
        )
    except IntegrityError:  # Two launches at once; the other one won.
        generation = Generation.objects.get(**lookup)
    return generation


@csrf_exempt
@xframe_options_exempt
@require_POST
def deep_link_choose(request):
    """The teacher picked an activity on the deep-linking page."""
    launch_id = request.POST.get("launch_id", "")
    try:
        message_launch = DjangoMessageLaunch.from_cache(
            launch_id, request, DjangoDbToolConf(), launch_data_storage=DjangoCacheDataStorage()
        )
    except LtiException:
        return _error(request, "This selection has expired. Close the dialog and try again.")
    if not message_launch.is_deep_link_launch() or not _is_instructor(message_launch):
        return _error(request, "Only teachers can choose an edurandom activity.", status=403)

    try:
        activity = Activity.objects.get(pk=request.POST.get("activity_id", "").strip())
    except (Activity.DoesNotExist, ValidationError, ValueError):
        return _error(request, "There's no edurandom activity with that code. Go back and check it.", status=404)

    resource = (
        DeepLinkResource()
        .set_url(request.build_absolute_uri(reverse("lti:launch")))
        .set_custom_params({"activity": str(activity.pk)})
        .set_title(activity.title)
    )
    html = message_launch.get_deep_link().output_response_form([resource])
    return HttpResponse(html)


def jwks(request):
    return JsonResponse(DjangoDbToolConf().get_jwks(), safe=False)


class EdurandomRegistration(DjangoDynamicRegistration):
    client_name = "edurandom"
    description = "Per-student datasets generated from your own R scripts."

    def get_target_link_uri(self):
        return self.request.build_absolute_uri(reverse("lti:launch"))

    def get_logo_uri(self):
        return self.request.build_absolute_uri(static("tool/logo.svg"))

    def get_claims(self):
        # email lets the content picker show the teacher their own activities.
        return ["iss", "sub", "name", "email"]

    def get_scopes(self):
        return [NRPS_SCOPE]

    def get_messages(self):
        return [
            {
                "type": "LtiDeepLinkingRequest",
                "target_link_uri": self.get_target_link_uri(),
                "label": "edurandom dataset",
            }
        ]


@xframe_options_exempt
def register(request):
    """LTI Dynamic Registration: a Moodle admin pastes this URL into Moodle."""
    if not request.GET.get("openid_configuration"):
        return render(
            request,
            "tool/register_help.html",
            {"register_url": request.build_absolute_uri(reverse("lti:register"))},
        )
    registration = EdurandomRegistration(request)
    try:
        registration.register()
    except Exception as exc:  # noqa: BLE001 - show the admin what went wrong
        logger.exception("Dynamic registration failed")
        return _error(request, f"Registration failed: {exc}")
    return HttpResponse(registration.complete_html())
