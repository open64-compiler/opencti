"""Expose retained test identities in Submit tests without granting execution."""
from .catalog import Catalog
from .records import StoreError


def retained_tests(stores):
    tests, problems = {}, []
    for store in stores:
        try:
            catalog = Catalog(store)
            for (_, test), label in catalog.test_labels.items():
                tests.setdefault(test, {'label':label, 'group':test.rpartition('/')[0] or 'Retained tests','histories':[]})
            for aid in catalog.original_attempts:
                attempt = catalog.items['attempt'][aid]
                test = attempt['test']
                entry = tests.setdefault(test, {'label':attempt.get('label',test), 'group':test.rpartition('/')[0] or 'Retained tests','histories':[]})
                entry['histories'].append({'campaign':catalog.items['campaign'][attempt['campaign_id']]['label'], 'attempt_id':aid})
        except (OSError, StoreError):
            problems.append('A results store is unavailable; its inventory could not be verified.')
    return tests, problems
