from django.contrib import admin
from django.urls import include, path

from tool import educator, views

urlpatterns = [
    path("", views.home, name="home"),
    path("admin/", admin.site.urls),
    path("accounts/", include("allauth.urls")),
    path("lti/", include("tool.lti_urls")),
    # Educator pages (sign-in required)
    path("dashboard/", educator.dashboard, name="dashboard"),
    path("scripts/new/", educator.script_new, name="script_new"),
    path("scripts/<int:pk>/", educator.script_detail, name="script_detail"),
    path("scripts/starter/<str:language>/", educator.starter, name="starter"),
    path("file-sets/new/", educator.file_set_new, name="file_set_new"),
    path("file-sets/<int:pk>/", educator.file_set_detail, name="file_set_detail"),
    path("file-sets/files/<int:pk>/", educator.variant_file, name="variant_file"),
    path("activities/new/", educator.activity_new, name="activity_new"),
    path("activities/<uuid:pk>/", educator.activity_detail, name="activity_detail"),
    path("activities/<uuid:pk>/answer-keys.csv", educator.activity_keys, name="activity_keys"),
    path("activities/<uuid:pk>/datasets.zip", educator.activity_bundle, name="activity_bundle"),
    # Pages reached from an LTI launch (signed links, no sign-in)
    path("view/<str:token>/", views.generation_page, name="generation"),
    path("view/<str:token>/run/", views.generation_run, name="generation_run"),
    path("class/<str:token>/", views.class_page, name="class"),
    path("class/<str:token>/answer-keys.csv", views.class_keys, name="class_keys"),
    path("class/<str:token>/datasets.zip", views.class_bundle, name="class_bundle"),
    path("download/<str:token>/", views.download, name="download"),
]
