import signal
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

from app import import_worker, worker_lifecycle


def test_import_finishes_its_claim_without_starting_an_index_after_sigterm(monkeypatch):
    handlers = {signal.SIGTERM: signal.SIG_DFL, signal.SIGINT: signal.SIG_DFL}

    def set_handler(signum, handler):
        previous = handlers[signum]
        handlers[signum] = handler
        return previous

    monkeypatch.setattr(worker_lifecycle.signal, "signal", set_handler)
    engine = Mock()
    monkeypatch.setattr(worker_lifecycle, "get_engine", lambda: engine)
    monkeypatch.setattr(import_worker, "get_settings", lambda: SimpleNamespace(app_env="test"))
    monkeypatch.setattr(import_worker, "configure_logging", Mock())
    claim = import_worker.Claim(uuid4(), uuid4(), 1, "fixture/example", "main")
    claim_next = Mock(return_value=claim)
    monkeypatch.setattr(import_worker, "claim_next", claim_next)
    index_next = Mock()
    monkeypatch.setattr(import_worker, "index_next", index_next)
    finished = []

    def process(_client, claimed):
        handlers[signal.SIGTERM](signal.SIGTERM, None)
        handlers[signal.SIGINT](signal.SIGINT, None)
        finished.append(claimed)

    monkeypatch.setattr(import_worker, "run_import", process)
    import_worker.main()

    assert finished == [claim]
    claim_next.assert_called_once()
    index_next.assert_not_called()
    engine.dispose.assert_called_once()
    assert handlers == {signal.SIGTERM: signal.SIG_DFL, signal.SIGINT: signal.SIG_DFL}
