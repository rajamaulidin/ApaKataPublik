from django.urls import path

from dashboard import views

app_name = "dashboard"

urlpatterns = [
    path("", views.home, name="home"),
    path("demo/", views.demo_preview, name="demo"),
    path("validate/", views.validate_url, name="validate_url"),
    path("jobs/create/", views.create_job, name="create_job"),
    path("jobs/<uuid:job_id>/", views.job_detail, name="job_detail"),
    path("jobs/<uuid:job_id>/status/", views.job_status, name="job_status"),
    path("jobs/<uuid:job_id>/download/<str:asset_type>/", views.download_asset, name="download_asset"),
    path("history/", views.history, name="history"),
    path("account/delete/", views.delete_account, name="delete_account"),
    path("terms/", views.terms, name="terms"),
    path("privacy/", views.privacy, name="privacy"),
]
