from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor

import pytest

from fahmm.web.jobs import JobQueue

OWNER = "a" * 32
OTHER = "b" * 32
RESOURCE = "c" * 32


def claim_from_process(path):
    claim = JobQueue(path, max_running=2).claim()
    return None if claim is None else claim.id


def test_jobs_are_persistent_owner_scoped_and_do_not_expose_worker_lease(tmp_path):
    path = tmp_path / "jobs.sqlite3"
    first = JobQueue(path, max_running=1)
    created = first.enqueue(OWNER, "transcribe", RESOURCE)
    lease = first.claim()
    assert lease is not None and lease.id == created.id and lease.lease_token
    second = JobQueue(path, max_running=1)
    assert second.get(OWNER, created.id).state == "running"
    assert second.get(OWNER, created.id).lease_token is None
    assert second.get(OTHER, created.id) is None
    assert not second.request_cancel(OTHER, created.id)
    assert second.request_cancel(OWNER, created.id)
    assert second.cancellation_requested(created.id, lease.lease_token) is True
    assert second.finish(created.id, lease.lease_token, "cancelled")
    assert not first.finish(created.id, lease.lease_token, "completed")
    assert first.get(OWNER, created.id).state == "cancelled"


def test_claims_across_instances_respect_one_shared_limit(tmp_path):
    path = tmp_path / "jobs.sqlite3"
    queues = [JobQueue(path, max_running=2) for _ in range(8)]
    for _ in range(12):
        queues[0].enqueue(OWNER, "minutes", RESOURCE)
    with ThreadPoolExecutor(max_workers=8) as pool:
        claims = list(pool.map(lambda queue: queue.claim(), queues))
    claimed = [claim for claim in claims if claim is not None]
    assert len(claimed) == 2
    assert len({claim.id for claim in claimed}) == 2
    assert queues[0].finish(claimed[0].id, claimed[0].lease_token, "completed")
    assert queues[1].claim() is not None
    with pytest.raises(ValueError, match="same concurrency limit"):
        JobQueue(path, max_running=10)


def test_cancel_queued_and_recover_only_after_workers_are_stopped(tmp_path):
    queue = JobQueue(tmp_path / "jobs.sqlite3")
    waiting = queue.enqueue(OWNER, "report", RESOURCE)
    assert queue.request_cancel(OWNER, waiting.id)
    assert queue.get(OWNER, waiting.id).state == "cancelled"
    assert queue.claim() is None
    active = queue.enqueue(OWNER, "report", RESOURCE)
    lease = queue.claim()
    assert lease is not None and lease.id == active.id
    assert queue.interrupt_running_after_workers_stopped() == 1
    assert queue.get(OWNER, active.id).state == "interrupted"
    assert not queue.finish(active.id, lease.lease_token, "completed")
    assert queue.claim() is None


def test_cancel_request_wins_race_with_completion(tmp_path):
    queue = JobQueue(tmp_path / "race.sqlite3")
    created = queue.enqueue(OWNER, "minutes", RESOURCE)
    lease = queue.claim()
    assert lease is not None and lease.lease_token
    assert queue.request_cancel(OWNER, created.id)
    assert queue.finish(created.id, lease.lease_token, "completed")
    assert queue.get(OWNER, created.id).state == "cancelled"


def test_claim_limit_is_shared_between_worker_processes(tmp_path):
    path = tmp_path / "process-jobs.sqlite3"
    queue = JobQueue(path, max_running=2)
    for _ in range(6):
        queue.enqueue(OWNER, "transcribe", RESOURCE)
    with ProcessPoolExecutor(max_workers=4) as pool:
        claims = list(pool.map(claim_from_process, [path] * 4))
    assert len([claim for claim in claims if claim is not None]) == 2


def test_bounded_admission_is_atomic_and_limits_each_session(tmp_path):
    queue = JobQueue(tmp_path / "bounded.sqlite3")

    def submit(_):
        try:
            return queue.enqueue_bounded(OWNER, "transcribe", RESOURCE, max_queued=2)
        except ValueError:
            return None

    with ThreadPoolExecutor(max_workers=8) as pool:
        accepted = list(pool.map(submit, range(8)))
    assert sum(job is not None for job in accepted) == 1
    queue.enqueue_bounded(OTHER, "minutes", RESOURCE, max_queued=2)
    with pytest.raises(ValueError, match="busy"):
        queue.enqueue_bounded("d" * 32, "report", RESOURCE, max_queued=2)


def test_upload_reservations_are_atomic_and_released_on_expiry(tmp_path):
    queue = JobQueue(tmp_path / "quota.sqlite3")
    owners = [f"{number:032x}" for number in range(1, 9)]
    for owner in owners:
        queue.create_session(owner, 10.0)

    def reserve(owner):
        return queue.reserve_upload(owner, owner, 100, per_session=100, total=300)

    with ThreadPoolExecutor(max_workers=8) as pool:
        outcomes = list(pool.map(reserve, owners))
    assert sum(outcomes) == 3
    accepted = owners[outcomes.index(True)]
    assert queue.forget_expired_session(accepted, 11.0)
    next_owner = owners[outcomes.index(False)]
    assert queue.reserve_upload(next_owner, next_owner, 100, per_session=100, total=300)


@pytest.mark.parametrize("value", ["../other", "A" * 32, "a" * 31, "a" * 33])
def test_rejects_invalid_identifiers(tmp_path, value):
    queue = JobQueue(tmp_path / "jobs.sqlite3")
    with pytest.raises(ValueError):
        queue.enqueue(value, "minutes", RESOURCE)
