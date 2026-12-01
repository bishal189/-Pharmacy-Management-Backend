import threading
from datetime import timedelta
from uuid import uuid4

from django.db import connection
from django.db.models import Sum
from django.utils import timezone

from apps.inventory.models import Batch


def day(n):
    return (timezone.localdate() + timedelta(days=n)).isoformat()


def send(client, url, body, key=None):
    return client.post(
        url, body, format="json", HTTP_IDEMPOTENCY_KEY=key or str(uuid4())
    )


def assert_ledger_matches():
    for batch in Batch.objects.all():
        assert batch.quantity == batch.movements.aggregate(s=Sum("change"))["s"]
        assert batch.quantity == batch.movements.first().balance_after


def run_together(*jobs):
    barrier = threading.Barrier(len(jobs))
    results = []

    def run(job):
        try:
            barrier.wait(timeout=10)
            results.append(job())
        finally:
            connection.close()

    threads = [threading.Thread(target=run, args=(job,)) for job in jobs]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert len(results) == len(jobs), "a request crashed or hung"
    return sorted(results)
