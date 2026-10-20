from application import process_memory


def test_the_share_is_of_the_functions_memory_and_none_outside_lambda(monkeypatch):
    monkeypatch.delenv("AWS_LAMBDA_FUNCTION_MEMORY_SIZE", raising=False)
    assert process_memory.limit_mb() is None and process_memory.share_used() == 0.0
    monkeypatch.setenv("AWS_LAMBDA_FUNCTION_MEMORY_SIZE", "4096")
    monkeypatch.setattr(process_memory, "resident_mb", lambda: 3482)
    assert process_memory.limit_mb() == 4096
    assert process_memory.share_used() == 3482 / 4096


def test_resident_memory_is_read_and_release_runs_anywhere():
    assert 0 < process_memory.resident_mb() <= max(process_memory.peak_mb(), 1) * 2
    process_memory.release()
