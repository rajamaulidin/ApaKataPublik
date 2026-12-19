import sys

import django
import pytest
from django.core.cache import cache
from django.template.context import BaseContext


@pytest.fixture(autouse=True)
def _clear_django_cache():
    """Keep LocMemCache clean between tests for deterministic probe caching and rate limiting."""
    cache.clear()
    yield
    cache.clear()

# Django 5.1.x calls `copy(super())` in BaseContext.__copy__, which fails with
# AttributeError on Python 3.14+ when django.test.Client snapshots template contexts.
# Target production runtime is python:3.12-slim where this guard is a no-op.
if sys.version_info >= (3, 14) and django.VERSION < (5, 2):

    def _base_context_copy(self):
        duplicate = self.__class__.__new__(self.__class__)
        duplicate.__dict__ = self.__dict__.copy()
        duplicate.dicts = self.dicts[:]
        return duplicate

    BaseContext.__copy__ = _base_context_copy
