from contextlib import contextmanager

from django.db import IntegrityError, transaction


@contextmanager
def refused_by_database(testcase, *fragments, any_of=()):
    with testcase.assertRaises(IntegrityError) as caught:
        with transaction.atomic():
            yield
    message = str(caught.exception)
    for fragment in fragments:
        testcase.assertIn(fragment, message)
    if any_of:
        testcase.assertTrue(any(name in message for name in any_of), f"expected one of {any_of} in: {message}")
