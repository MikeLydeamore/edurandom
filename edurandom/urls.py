from django.contrib import admin
from django.urls import include, path

from tool import views

urlpatterns = [
    path("", views.home, name="home"),
    path("admin/", admin.site.urls),
    path("lti/", include("tool.lti_urls")),
    path("view/<str:token>/", views.generation_page, name="generation"),
    path("class/<str:token>/", views.class_page, name="class"),
    path("download/<str:token>/", views.download, name="download"),
]
