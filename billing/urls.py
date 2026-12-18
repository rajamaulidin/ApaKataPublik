from django.urls import path

from billing import views

app_name = "billing"

urlpatterns = [
    path("langganan/", views.pricing, name="pricing"),
    path("billing/checkout/<str:package_code>/", views.checkout_create, name="checkout_create"),
    path("billing/simulate/<str:invoice_number>/", views.simulate_qris, name="simulate_qris"),
    path("billing/webhooks/doku/", views.doku_webhook, name="doku_webhook"),
]
