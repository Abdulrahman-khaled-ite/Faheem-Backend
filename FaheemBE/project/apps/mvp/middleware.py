import logging
from time import monotonic
from uuid import uuid4

from django.http import JsonResponse
from django.shortcuts import render

from .support import config, encoded, recovery_held
from .telemetry import record_request_sample


LOG = logging.getLogger("faheem.requests")


class RequestTelemetryMiddleware:
    def __init__(self, response):
        self.response = response

    def __call__(self, request):
        started = monotonic()
        request_id = uuid4()
        response = self.response(request)
        response["X-Request-ID"] = str(request_id)
        if config("request_telemetry"):
            match = getattr(request, "resolver_match", None)
            route = match.route if match and match.route else "unresolved"
            elapsed_ms = round((monotonic() - started) * 1000)
            LOG.info(encoded({"correlation_id": request_id, "route": route,
                              "status": response.status_code, "elapsed_ms": elapsed_ms}))
            if match and request_id.int % config("telemetry_sample_every") == 0:
                record_request_sample(route, response.status_code, elapsed_ms)
        return response


class RecoveryHoldMiddleware:
    def __init__(self, response):
        self.response = response

    def __call__(self, request):
        if request.path.rstrip("/") != "/up" and recovery_held():
            if request.path.startswith("/api/"):
                response = JsonResponse({"detail": "RECOVERY_HOLD"}, status=503)
            else:
                response = render(request, "mvp/request_error.html", {"recovery_in_progress": True}, status=503)
            response["Cache-Control"] = "no-store"
            return response
        return self.response(request)
