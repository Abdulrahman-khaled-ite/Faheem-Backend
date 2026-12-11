import json
from functools import lru_cache, wraps
from ipaddress import ip_address

from django.conf import settings
from django.db import connection
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods
from redis import Redis, RedisError
from redis.backoff import NoBackoff
from redis.retry import Retry
from rest_framework import serializers as s

from .support import Rejected, config, digest, one, require


_READ_BUDGET = """
local hits = tonumber(redis.call('GET', KEYS[1]) or '0')
if hits >= tonumber(ARGV[1]) then
    return 0
end
if redis.call('INCR', KEYS[1]) == 1 then
    redis.call('EXPIRE', KEYS[1], 60)
end
return 1
"""


def _retry_after(reply, error):
    if error.status == 503 and error.code == "MANAGED_COPY_UNAVAILABLE":
        reply["Retry-After"] = "60"


@lru_cache(maxsize=1)
def _read_budget_connection(url):
    return Redis.from_url(url, socket_connect_timeout=0.2, socket_timeout=0.2, retry=Retry(NoBackoff(), 0))


def _limit_student_reads(bucket, maximum):
    hashed = digest(bucket)
    try:
        allowed = _read_budget_connection(settings.MVP_REDIS_URL).eval(
            _READ_BUDGET, 1, f"{settings.MVP_REDIS_PREFIX}:read-budget:{hashed}", maximum)
    except RedisError:
        rate_limit(bucket, maximum)
        return
    require(allowed == 1, 429, "RATE_LIMIT_EXCEEDED")


def available():
    return connection.vendor == "postgresql"


def limit(request, group, maximum):
    if maximum is None:
        return
    if group == "student":
        maximum = config("student_ip_limit")
    address = request.META.get("REMOTE_ADDR", "")
    if settings.MVP_TRUST_PROXY and (forwarded := request.META.get("HTTP_X_REAL_IP")):
        try:
            address = str(ip_address(forwarded))
        except ValueError:
            pass
    if group == "student" and request.method == "GET" and config("redis_read_rate_limits"):
        _limit_student_reads(f"ip:student-read:{address}", maximum)
        return
    rate_limit(f"ip:{group}:{address}", maximum)


def rate_limit(bucket, maximum):
    row = one("""
        INSERT INTO faheem_mvp.mvp_rate_limits (bucket,expires_at,hits) VALUES (%s,now()+interval '1 minute',1)
        ON CONFLICT (bucket) DO UPDATE SET
            hits=CASE WHEN mvp_rate_limits.expires_at<=now() THEN 1 ELSE least(mvp_rate_limits.hits,%s)+1 END,
            expires_at=CASE WHEN mvp_rate_limits.expires_at<=now() THEN excluded.expires_at ELSE mvp_rate_limits.expires_at END
        RETURNING hits
    """, (digest(bucket), maximum))
    require(row["hits"] <= maximum, 429, "RATE_LIMIT_EXCEEDED")


def api(method, group="student", maximum=60):
    def decorate(view):
        @csrf_exempt
        @require_http_methods([method])
        @wraps(view)
        def handle(request, *args, **kwargs):
            try:
                require(available(), 503, "POSTGRESQL_REQUIRED")
                limit(request, group, maximum)
                reply = view(request, *args, **kwargs)
                if not isinstance(reply, HttpResponse):
                    reply = JsonResponse(reply, safe=isinstance(reply, dict))
            except Rejected as error:
                reply = JsonResponse({"detail": error.code or "REQUEST_REJECTED"}, status=error.status)
                _retry_after(reply, error)
            reply["Cache-Control"] = "no-store"
            return reply
        return handle
    return decorate


def web(methods, group=None, maximum=None, database=True):
    def decorate(view):
        @require_http_methods(methods)
        @wraps(view)
        def handle(request, *args, **kwargs):
            try:
                if database:
                    require(available(), 503, "POSTGRESQL_REQUIRED")
                if available():
                    limit(request, group, maximum)
                reply = view(request, *args, **kwargs)
            except Rejected as error:
                reply = render(request, "mvp/request_error.html", {"status": error.status, "code": error.code},
                               status=error.status)
                _retry_after(reply, error)
            reply["Cache-Control"] = "no-store"
            return reply
        return handle
    return decorate


def json_body(request, maximum=65_536):
    require(request.content_type == "application/json", 415)
    try:
        require(len(request.body) <= maximum, 413)
        data = json.loads(request.body)
    except ValueError:
        require(False, 422, "INVALID_JSON")
    require(isinstance(data, dict), 422, "INVALID_INPUT")
    return data


def params(data, **fields):
    schema = s.Serializer()
    schema.fields.update(fields)
    parsed = schema.run_validation(data)
    return parsed


def checked_params(data, **fields):
    try:
        return params(data, **fields)
    except s.ValidationError:
        require(False, 422, "INVALID_INPUT")


def text(max_length, **kwargs):
    return s.CharField(max_length=max_length, **kwargs)


def integer(max_value=2**63 - 1, **kwargs):
    return s.IntegerField(min_value=1, max_value=max_value, **kwargs)
