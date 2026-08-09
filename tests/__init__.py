"""Marks this directory as a package so `from tests.X import ...` resolves here.

Without this file `tests` is only an implicit namespace package. That works
until the suite runs in an environment where something else installs a real
top-level `tests` package - pytest-homeassistant-custom-component does, and it
lives in site-packages. A regular package beats a namespace package, so the
cross-module imports in test_api_sensors.py and test_dynamic_setup.py then
fail with "No module named 'tests.test_kostal_api'", which reads like a typo
rather than a shadowed import.

conftest.py additionally puts the repository root first on sys.path, so this
directory wins over site-packages either way.
"""
