import json
from types import SimpleNamespace

import httpcore
import httpx
import pytest

from experiments.course_study.runners import course_bailian_network as network
from experiments.course_study.runners.course_bailian import URL


def _answer(owner=None, address='8.140.217.18'):
    owner = owner if owner is not None else 'geo.' + network.HOST
    return {'Status': 0, 'TC': False, 'Answer': [
        {'name': network.HOST + '.', 'type': 5, 'data': owner + '.'},
        {'name': owner + '.', 'type': 1, 'data': address},
    ]}


@pytest.mark.parametrize('document', [
    {'Status': 3, 'Answer': []}, {**_answer(), 'TC': True}, _answer('unrelated.example'),
    _answer(address='127.0.0.1'), _answer(address='198.18.0.40'), _answer(address='224.1.2.3'),
])
def test_scoped_lookup_rejects_bad_or_unrelated_answers(document):
    with pytest.raises(ValueError):
        network._answer_addresses(document)


@pytest.mark.parametrize('interface', ['utun8', 'lo0', 'ipsec1'])
def test_macos_route_refuses_non_physical_interfaces(monkeypatch, interface):
    monkeypatch.setattr(network.sys, 'platform', 'darwin')
    monkeypatch.setattr(network.subprocess, 'run', lambda *a, **kw: SimpleNamespace(stdout=f' interface: {interface}\n'))
    with pytest.raises(ValueError, match='physical interface'):
        network._physical_route('8.140.217.18')


def test_direct_pool_changes_only_the_dial_ip_and_preserves_tls_names(monkeypatch):
    dialed, encrypted, writes = [], [], []
    monkeypatch.setenv('HTTPS_PROXY', 'http://127.0.0.1:9')  # ambient proxy must not affect either direct connection
    monkeypatch.setattr(network, '_physical_route', lambda address: 'en0')

    class DummyStream(httpcore.NetworkStream):
        def __init__(self, hostname):
            self.hostname = hostname
            raw = json.dumps(_answer()).encode() if hostname == network.DNS_HOST else b''
            status = b'200 OK' if raw else b'404 Not Found'
            self.response = (b'HTTP/1.1 ' + status + b'\r\nContent-Length: ' + str(len(raw)).encode()
                             + b'\r\nConnection: close\r\n\r\n' + raw)

        def read(self, max_bytes, timeout=None):
            out, self.response = self.response[:max_bytes], self.response[max_bytes:]
            return out

        def write(self, buffer, timeout=None):
            writes.append((self.hostname, buffer.lower()))

        def start_tls(self, ssl_context, server_hostname=None, timeout=None):
            assert ssl_context.check_hostname
            encrypted.append(server_hostname)
            return self

        def close(self):
            pass

        def get_extra_info(self, info):
            return None

    def connect(self, host, port, **kwargs):
        dialed.append((host, port))
        return DummyStream(self.hostname)

    monkeypatch.setattr(httpcore.SyncBackend, 'connect_tcp', connect)
    with network.bailian_client() as (client, backend):
        got = network.verify_bailian_direct(client, backend)
        assert got == {'http_status': 404, 'tls_reached': True, 'interface': 'en0',
                       'transport': network.BAILIAN_TRANSPORT, 'model_calls': 0}
        with pytest.raises(httpx.UnsupportedProtocol):
            client.post('https://openrouter.ai/api/alpha/decisions')
        assert client.post(URL, json={'synthetic': 'no real credentials'}).status_code == 404

    assert dialed == [(network.DNS_BOOTSTRAP_IP, 443), ('8.140.217.18', 443)] * 2
    assert encrypted == [network.DNS_HOST, network.HOST] * 2
    resolver_http = b''.join(part for host, part in writes if host == network.DNS_HOST)
    assert b'get /resolve?name=dashscope.aliyuncs.com&type=a ' in resolver_http
    assert b'authorization:' not in b''.join(part for _, part in writes)
    assert b'\r\nhost: dashscope.aliyuncs.com\r\n' in b''.join(part for host, part in writes if host == network.HOST)


def test_probe_stops_on_unavailable_service():
    http = httpx.MockTransport(lambda request: httpx.Response(503))
    with httpx.Client(transport=http) as client, pytest.raises(network.BailianDirectError, match='503; no dispatch'):
        network.verify_bailian_direct(client, SimpleNamespace(last_interface=None))
