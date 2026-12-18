"""Course-only direct Bailian transport with a scoped AliDNS lookup."""

import re
import subprocess
import sys
from contextlib import contextmanager
from ipaddress import IPv4Address
from urllib.parse import urlsplit

import httpcore
import httpx

from experiments.course_study.runners.course_bailian import ENDPOINT, URL
from experiments.course_study.runners.experiment_model_meter import ModelMeterStop

HOST = urlsplit(ENDPOINT).hostname
PROBE_URL = ENDPOINT + '/models'
DNS_HOST = 'dns.alidns.com'
DNS_BOOTSTRAP_IP = '223.5.5.5'
DNS_URL = f'https://{DNS_HOST}/resolve?name={HOST}&type=A'
BAILIAN_TRANSPORT = 'https-direct-scoped-alidns-v1'


class BailianDirectError(ModelMeterStop):
    """Sanitized pre-dispatch direct-connect errors."""


def _physical_route(ip):
    """Don't silently turn a Clash/system tunnel into the direct path on this Mac."""
    if sys.platform != 'darwin':
        return None
    result = subprocess.run(['/sbin/route', '-n', 'get', ip], capture_output=True, text=True,
                            check=True, timeout=2)
    match = re.search(r'^\s*interface:\s*(en[0-9]+)\s*$', result.stdout, re.MULTILINE)
    if match is None:
        raise ValueError('the selected address does not have a physical interface route')
    return match.group(1)


def _answer_addresses(document):
    if document['Status'] != 0 or document.get('TC') or not isinstance(rows := document['Answer'], list):
        raise ValueError('AliDNS did not return an answer')
    # Only accept records from the queried hostname or its observed in-domain CNAME chain.
    owner = HOST
    for _ in range(6):
        records = [r for r in rows if isinstance(r, dict) and isinstance(r.get('name'), str)
                   and r['name'].rstrip('.').lower() == owner and type(r.get('type')) is int]
        aliases = [r['data'].rstrip('.').lower() for r in records if r['type'] == 5]
        addresses = {IPv4Address(r['data']) for r in records if r['type'] == 1 and isinstance(r['data'], str)}
        if addresses and not aliases:
            if any(not address.is_global or address.is_multicast for address in addresses):
                raise ValueError('Bailian DNS answer contains a non-public address')
            return tuple(str(address) for address in sorted(addresses))
        if len(aliases) != 1 or not aliases[0].endswith('.' + HOST):
            break
        owner = aliases[0]
    raise ValueError('AliDNS did not return an admissible Bailian address')


class _DirectAddress(httpcore.SyncBackend):
    def __init__(self, hostname, lookup):
        self.hostname = hostname
        self.lookup = lookup
        self.last_interface = None

    def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        if (host, port) != (self.hostname, 443):
            raise httpcore.ConnectError('address routing is limited to one HTTPS host')
        try:
            ip = self.lookup()
            self.last_interface = _physical_route(ip)
        except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError, OSError, subprocess.SubprocessError):
            raise httpcore.ConnectError('scoped direct lookup or interface check failed') from None
        # Change the dial address only: httpcore still verifies TLS with the original hostname.
        return super().connect_tcp(ip, port, timeout=timeout, local_address=local_address,
                                   socket_options=socket_options)


class _ScopedTransport(httpx.HTTPTransport):
    def __init__(self, backend, allowed):
        self._allowed = frozenset(allowed)
        # Use httpx's request/stream/exception adapter with an injected httpcore backend.
        # The course manifest pins both versions.
        self._pool = httpcore.ConnectionPool(
            ssl_context=httpx.create_ssl_context(verify=True, trust_env=False), network_backend=backend, retries=0)

    def handle_request(self, request):
        if (request.method, str(request.url)) not in self._allowed:
            raise httpx.UnsupportedProtocol('not an approved direct course endpoint', request=request)
        return super().handle_request(request)


@contextmanager
def bailian_client():
    resolver_backend = _DirectAddress(DNS_HOST, lambda: DNS_BOOTSTRAP_IP)
    resolver_transport = _ScopedTransport(resolver_backend, {('GET', DNS_URL)})
    with httpx.Client(trust_env=False, follow_redirects=False, transport=resolver_transport) as resolver:
        def lookup():
            response = resolver.get(DNS_URL, timeout=5, headers={'Accept': 'application/dns-json'})
            response.raise_for_status()
            return _answer_addresses(response.json())[0]

        backend = _DirectAddress(HOST, lookup)
        transport = _ScopedTransport(backend, {('HEAD', PROBE_URL), ('POST', URL)})
        with httpx.Client(trust_env=False, follow_redirects=False, transport=transport) as client:
            yield client, backend


def verify_bailian_direct(client, backend):
    try:
        response = client.head(PROBE_URL, timeout=12, follow_redirects=False)
    except httpx.HTTPError as exc:
        raise BailianDirectError(f'Bailian direct HTTPS probe failed ({type(exc).__name__}); no dispatch') from None
    if response.status_code not in {200, 401, 403, 404, 405}:
        raise BailianDirectError(f'Bailian direct HTTPS probe returned HTTP {response.status_code}; no dispatch')
    return {'http_status': response.status_code, 'tls_reached': True, 'interface': backend.last_interface,
            'transport': BAILIAN_TRANSPORT, 'model_calls': 0}
