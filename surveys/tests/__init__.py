"""Compatibility for the Django 5.1 test client on the project's Python 3.14 runtime."""
import sys

import django

if sys.version_info >= (3, 14) and django.VERSION[:2] == (5, 1):
    import django.test.client as _client
    from django.test.utils import ContextList

    def _capture_template(store, signal, sender, template, context, **kwargs):
        # Django 5.1 copies super() when cloning Context; Python 3.14 changed that
        # operation. Capture the visible values while the template is still on stack.
        store.setdefault("templates", []).append(template)
        store.setdefault("context", ContextList()).append(context.flatten())

    _client.store_rendered_templates = _capture_template
