from dataclasses import dataclass
from hashlib import sha256
from hmac import compare_digest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sqlite3
from urllib.parse import urlsplit

from .desk import IntakeDesk
from .schema import ContractError, encode, key


BODY_LIMIT = 512 * 1024
LOOKUP_ROUTE = '/api/route-renewal'
EXPOSURE_ROUTE = '/api/outcomes'
EXPERIMENT = True
ROUTES = [
    ('GET', '/healthz', 'open'), ('GET', '/routes', 'open'), ('GET', '/api/status', 'publisher'),
    ('POST', '/api/releases', 'publisher'), ('POST', LOOKUP_ROUTE, 'reader'),
]
if EXPERIMENT:
    ROUTES.append(('POST', EXPOSURE_ROUTE, 'reader'))
ROUTE_MAP = {(method, route): permission for method, route, permission in ROUTES}
CONFLICTS = {'command_conflict', 'revision_conflict', 'feedback_conflict'}


@dataclass(frozen=True, slots=True)
class Identity:
    actor: str
    publisher: bool
    replay: bool


class Gateway:
    def __init__(self, auth_file):
        configured = json.loads(Path(auth_file).read_text(encoding='utf-8'))
        identities = {}
        for item in configured['accounts']:
            digest = bytes.fromhex(item['token_sha256'])
            if len(digest) != 32 or digest in identities:
                raise ValueError('gateway identity digests must be distinct SHA-256 values')
            identities[digest] = Identity(key(item['actor'], 'actor'), item.get('publisher') is True, item.get('replay') is True)
        self.identities = identities

    def identify(self, authorization):
        scheme, _, raw = (authorization or '').partition(' ')
        if scheme.casefold() != 'bearer' or not raw or len(raw) > 256:
            return None
        presented = sha256(raw.encode('utf-8')).digest()
        for digest, identity in self.identities.items():
            if compare_digest(presented, digest):
                return identity
        return None

    @staticmethod
    def enforce_time(identity, body):
        if 'at' in body and not identity.replay:
            raise ContractError('time_override_denied', 'only a replay identity can set evaluation time')


class RequestHandler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(8)
        super().setup()

    def log_message(self, fmt, *values):
        super().log_message('%s status=%s', self.command, values[1] if len(values) > 1 else '-')

    def response(self, status, body):
        data = encode(body).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def error(self, status, code, detail):
        self.response(status, {'error': {'code': code, 'detail': detail}})

    def request_body(self):
        if self.headers.get_content_type() != 'application/json':
            raise ContractError('unsupported_content', 'send application/json')
        lengths = self.headers.get_all('Content-Length', [])
        length = lengths[0] if len(lengths) == 1 else ''
        if self.headers.get('Transfer-Encoding') or not length.isascii() or not length.isdecimal() or len(length) > 8:
            raise ContractError('invalid_length', 'provide one numeric Content-Length')
        size = int(length)
        if not 0 < size <= BODY_LIMIT:
            raise ContractError('body_limit', f'maximum body is {BODY_LIMIT} bytes')
        chunk = self.rfile.read(size)
        if len(chunk) != size:
            raise ContractError('invalid_length', 'incomplete request body')
        body = json.loads(chunk.decode('utf-8'), parse_constant=self.bad_constant, object_pairs_hook=self.object_fields)
        if not isinstance(body, dict):
            raise ContractError('invalid_body', 'expected a JSON object')
        return body

    @staticmethod
    def bad_constant(value):
        raise ContractError('invalid_number', value)

    @staticmethod
    def object_fields(pairs):
        output = {}
        for name, value in pairs:
            if name in output:
                raise ContractError('duplicate_field', name)
            output[name] = value
        return output

    def do_GET(self):
        self.handle_route('GET')

    def do_POST(self):
        self.handle_route('POST')

    def handle_route(self, method):
        try:
            parsed = urlsplit(self.path)
            if parsed.query or parsed.fragment:
                raise ContractError('url_parameters', 'send business parameters as JSON')
            path = parsed.path
            mode = ROUTE_MAP.get((method, path))
            if mode is None:
                return self.error(404, 'not_found', 'consult /routes')
            if mode == 'open':
                if path == '/healthz':
                    return self.response(200, {'status': 'ok', 'service': 'shoreadopt'})
                return self.response(200, {'routes': [{'method': verb, 'path': route, 'permission': role}
                                                        for verb, route, role in ROUTES]})
            identity = self.server.gateway.identify(self.headers.get('Authorization'))
            if identity is None:
                return self.error(401, 'identity_required', 'use a configured gateway credential')
            if mode == 'publisher' and not identity.publisher:
                return self.error(403, 'publisher_required', 'this identity can only query')
            desk = self.server.desk
            if method == 'GET':
                return self.response(200, desk.status())
            body = self.request_body()
            if path == '/api/releases':
                result = desk.publish(body)
            else:
                Gateway.enforce_time(identity, body)
                result = desk.lookup(body, identity.actor) if path == LOOKUP_ROUTE else desk.feedback(body, identity.actor)
            return self.response(200, result)
        except ContractError as error:
            status = 409 if error.code in CONFLICTS else 400
            if error.code in {'actor_mismatch', 'time_override_denied'}:
                status = 403
            if error.code == 'unsupported_content':
                status = 415
            if error.code == 'body_limit':
                status = 413
            return self.error(status, error.code, str(error))
        except (ValueError, RecursionError):
            return self.error(400, 'malformed_request', 'could not decode request')
        except sqlite3.OperationalError as error:
            if error.sqlite_errorcode not in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}:
                raise
            return self.error(503, 'try_again', 'the release journal is occupied')


def serve(host, port, database, credentials):
    with ThreadingHTTPServer((host, port), RequestHandler) as server:
        server.desk = IntakeDesk(database)
        server.gateway = Gateway(credentials)
        server.serve_forever()
