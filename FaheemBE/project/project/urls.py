from django.contrib import admin
from django.urls import include, path
from django.conf import settings
from django.conf.urls.static import static
from django.core.exceptions import ImproperlyConfigured

if settings.LEGACY_FAHEEM_ENABLED and not settings.DEBUG:
    raise ImproperlyConfigured("The older Django API is for isolated development data.")

urlpatterns = [
    path('api/v1/', include('apps.mvp.api_urls')),
    path('', include('apps.mvp.web_urls')),
]

if settings.DEBUG and settings.LEGACY_FAHEEM_ENABLED:
    urlpatterns += [
        path('admin/', admin.site.urls),
        path('api/v1/', include('apps.api.urls')),
    ]
if settings.DEBUG:
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
