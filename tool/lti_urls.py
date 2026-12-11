from django.urls import path

from . import lti

app_name = "lti"

urlpatterns = [
    path("login/", lti.login, name="login"),
    path("launch/", lti.launch, name="launch"),
    path("jwks/", lti.jwks, name="jwks"),
    path("register/", lti.register, name="register"),
    path("deep-link/", lti.deep_link_choose, name="deep_link_choose"),
]
