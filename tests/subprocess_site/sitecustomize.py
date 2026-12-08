"""Test suite only: Python subprocesses that tests start (``python -m qstudio_api.migrate`` and the like) read
their settings from the environment the test gives them, as the test process itself does (tests/conftest.py).
The application never loads this file: tests/conftest.py puts this folder on PYTHONPATH for the tests' children."""

try:
    import qstudio_config

    qstudio_config.use_process_environment()
except ImportError:  # a child that is not Qaulium Studio
    pass
