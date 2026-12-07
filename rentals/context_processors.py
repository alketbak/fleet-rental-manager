from django.conf import settings


def app_settings(request):
    return {"CURRENCY": settings.CURRENCY, "DEMO_MODE": settings.DEMO_MODE}
