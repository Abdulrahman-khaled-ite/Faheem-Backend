from django.db import DatabaseError, connection

from .support import insert, query


def record_request_sample(route, status, elapsed_ms):
    if connection.vendor != "postgresql":
        return
    try:
        insert("request_latency_samples", {"route": route[:150], "status": status, "elapsed_ms": elapsed_ms})
    except DatabaseError:
        # Metrics availability must not change a request's result.
        return


def request_latency():
    return query("""
        SELECT route,count(*) AS samples,count(*) FILTER (WHERE status>=500) AS server_errors,
            round(percentile_cont(0.95) WITHIN GROUP (ORDER BY elapsed_ms)::numeric,1)::double precision AS p95_ms,
            round(percentile_cont(0.99) WITHIN GROUP (ORDER BY elapsed_ms)::numeric,1)::double precision AS p99_ms
        FROM faheem_mvp.request_latency_samples WHERE observed_at>now()-interval '1 hour'
        GROUP BY route ORDER BY count(*) DESC,route LIMIT 50
    """)
