"""Read and cancel attempts in one operator-configured native dTM pilot."""

from http import HTTPStatus
import platform
import re

from . import dtm_pilot as pilot
from .api import APIError, Route
from .config import valid_port

JOBS = '/v1/dtm-pilot/jobs'
ATTEMPT = re.compile(JOBS + r'/([0-9a-f]{32})(/cancel)?')
LIMIT = 100


class DtmDashboard:
    def __init__(self, spool, port, checkout):
        if platform.system() != 'Linux':
            raise ValueError('The dTM pilot dashboard must run in the isolated Linux scheduler environment')
        pilot.workspace(spool, '0' * 32)
        if spool == checkout or checkout in spool.parents:
            raise ValueError('The pilot spool must be outside the checkout')
        self.spool = spool
        self.port = valid_port(port)
        if not self.port:
            raise ValueError('Specify the configured Java dTM pilot port')

    @staticmethod
    def summary(receipt):
        variant = receipt['variant']
        return {'ticket': receipt['ticket'], 'variant': variant,
                'case': f'{pilot.UNIT}/{pilot.case_name(variant)}', 'state': receipt['state'],
                'tag': receipt.get('tag')}

    def job(self, ticket, cancel=False):
        try:
            work = pilot.workspace(self.spool, ticket)
            if not work.exists():
                raise APIError(HTTPStatus.NOT_FOUND, 'unknown_pilot_ticket', 'This pilot ticket was not found.')
            receipt = pilot.cancel(work, self.port) if cancel else pilot.status(work)
            return self.summary(receipt)
        except APIError:
            raise
        except (OSError, ValueError, TypeError, KeyError, RecursionError) as exc:
            message = ('Cancellation could not be confirmed. Refresh this attempt before retrying.' if cancel
                       else 'The saved status for this pilot ticket is unavailable.')
            raise APIError(HTTPStatus.SERVICE_UNAVAILABLE, 'pilot_status_unavailable', message) from exc

    def jobs(self):
        try:
            pilot.private_directory(self.spool)
            tickets = sorted(path.name[4:] for path in self.spool.iterdir()
                             if path.name.startswith('job-') and pilot.TICKET.fullmatch(path.name[4:]))
        except (OSError, ValueError) as exc:
            raise APIError(HTTPStatus.SERVICE_UNAVAILABLE, 'pilot_spool_unavailable',
                           'The configured pilot spool is unavailable.') from exc
        items = []
        for ticket in tickets[:LIMIT]:
            try:
                items.append(self.job(ticket))
            except APIError:
                items.append({'ticket': ticket, 'state': 'unavailable'})
        return {'jobs': items, 'total': len(tickets)}

    def resolve(self, path, query):
        match = ATTEMPT.fullmatch(path)
        if path != JOBS and match is None:
            return None
        if query:
            raise APIError(HTTPStatus.BAD_REQUEST, 'unexpected_query', 'This route takes no query parameters.')
        if path == JOBS:
            return Route(read=self.jobs)
        ticket, action = match.groups()
        if action is None:
            return Route(read=lambda: self.job(ticket))

        def cancel(body):
            if body:
                raise APIError(HTTPStatus.BAD_REQUEST, 'unexpected_body', 'Cancellation accepts only an empty JSON object.')
            return self.job(ticket, cancel=True)

        return Route(write=cancel, json_body=True)
