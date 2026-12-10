from __future__ import annotations

import importlib.util
import io
import json
import shlex
import socket
import ssl
import sys
import threading
from contextlib import nullcontext
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location('terminal_agent_security', Path(__file__).parents[3] / 'scripts' / 'terminal_agent.py')
agent = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = agent
spec.loader.exec_module(agent)


def test_agent_default_origin_policy_allows_all_unless_restricted(monkeypatch):
    monkeypatch.delenv('NEXORA_AGENT_ALLOWED_ORIGINS', raising=False)
    assert agent._backend_origin('http://127.0.0.1:5010/dashboard') == 'http://127.0.0.1:5010'
    assert agent._backend_origin('http://192.168.56.1:5400/access/workspace') == 'http://192.168.56.1:5400'
    monkeypatch.setenv('NEXORA_AGENT_ALLOWED_ORIGINS', 'https://netops.example')
    assert agent._backend_origin('https://netops.example/path') == 'https://netops.example'
    with pytest.raises(PermissionError):
        agent._backend_origin('https://attacker.example')


@pytest.mark.parametrize('filename', ['cmd.exe', 'powershell.exe', 'launcher.cmd', 'launcher.bat'])
def test_agent_rejects_arbitrary_program_paths(tmp_path, filename):
    path = tmp_path / filename
    path.write_text('test fixture; never execute')
    with pytest.raises(PermissionError):
        agent._resolve_executable('putty', str(path))
    valid = tmp_path / 'putty.exe'
    valid.write_text('test fixture; never execute')
    assert agent._resolve_executable('putty', str(valid)) == str(valid.resolve())


@pytest.mark.parametrize('origin,backend', [
    ('https://attacker.example', 'https://netops.example'),
    ('https://netops.example', 'https://other.example'),
])
def test_agent_checks_browser_origin_before_token_exchange(monkeypatch, origin, backend):
    monkeypatch.setenv('NEXORA_AGENT_ALLOWED_ORIGINS', 'https://netops.example,https://other.example')
    monkeypatch.setattr(agent, '_exchange_token', lambda *a: pytest.fail('Untrusted browser reached token exchange'))
    payload = json.dumps({'backend_url': backend, 'session_token': 'synthetic', 'client': 'putty'}).encode()
    handler = object.__new__(agent.AgentHandler)
    handler.path = '/v1/terminal/launch'
    handler.headers = {'Origin': origin, 'Content-Length': str(len(payload))}
    handler.rfile = io.BytesIO(payload)
    responses = []
    handler._send = lambda status, body: responses.append((status, body))
    handler.do_POST()
    assert responses[0][0] == 400
    assert responses[0][1]['success'] is False


def test_agent_verifies_backend_tls_by_default(monkeypatch):
    monkeypatch.setenv('NEXORA_AGENT_ALLOWED_ORIGINS', 'https://netops.example')
    monkeypatch.delenv('NEXORA_AGENT_TLS_VERIFY', raising=False)
    seen = []
    def response(request, *, timeout, context):
        seen.append(context)
        return nullcontext(io.BytesIO(b'{"success":true}'))
    monkeypatch.setattr(agent, 'urlopen', response)
    agent._exchange_token('https://netops.example', 'synthetic')
    agent._web_json_request('https://netops.example/api/test', {})
    assert all(context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname for context in seen)
    assert len(seen) == 2


@pytest.mark.parametrize('details', [
    {'ip': '192.0.2.1', 'user': '-oProxyCommand=bad', 'port': 22},
    {'ip': '-bad', 'user': 'operator', 'port': 22},
    {'ip': '192.0.2.1', 'user': 'operator', 'port': 70000},
])
def test_agent_rejects_ssh_option_injection(monkeypatch, details):
    monkeypatch.setattr(agent.subprocess, 'Popen', lambda *a, **kw: pytest.fail('Invalid connection spawned process'))
    with pytest.raises(ValueError):
        agent._launch_client('standard', 'ssh', details)


def test_agent_passes_password_as_one_argument(monkeypatch):
    calls = []
    monkeypatch.setattr(agent.subprocess, 'Popen', lambda *args, **kwargs: calls.append((args, kwargs)))
    password = 'synthetic" & command'
    agent._launch_client('putty', 'putty.exe', {'ip': '192.0.2.1', 'user': 'operator', 'password': password, 'port': 22})
    assert calls[0][0][0][-1] == password
    assert not calls[0][1].get('shell')


def test_securecrt_opens_separate_sessions_in_tabs(monkeypatch):
    launches = []
    monkeypatch.setattr(agent.subprocess, 'Popen', lambda args, **kwargs: launches.append(args))

    for port in (49152, 49153):
        agent._launch_client('securecrt', 'SecureCRT.exe', {
            'ip': '127.0.0.1', 'user': 'operator', 'port': port, 'password': 'synthetic password',
        })

    assert launches == [
        ['SecureCRT.exe', '/T', '/SSH2', '/L', 'operator', '/P', str(port), '/PASSWORD', 'synthetic password', '127.0.0.1']
        for port in (49152, 49153)
    ]


def test_xshell_requests_named_tab_and_preserves_the_connection_url(monkeypatch):
    launches = []
    monkeypatch.setattr(agent.subprocess, 'Popen', lambda args, **kwargs: launches.append(args))

    agent._launch_client('xshell', 'Xshell.exe', {
        'ip': '127.0.0.1', 'user': 'operator', 'port': 49152, 'password': 'test @pass',
        'host_key_alias': '[192.0.2.10]:33226',
    })

    assert launches == [[
        'Xshell.exe', '-newtab', 'SSH [192.0.2.10]:33226', '-url',
        'ssh://operator:test%20%40pass@[192.0.2.10]:33226',
    ]]


@pytest.mark.parametrize('password', ['', "pass'$(printf unsafe);&"])
def test_mobaxterm_requests_tab_with_quoted_ssh_arguments(monkeypatch, password):
    launches = []
    monkeypatch.setattr(agent.subprocess, 'Popen', lambda args, **kwargs: launches.append(args))
    username = "net user'$(printf unsafe)"
    agent._launch_client('mobaxterm', 'MobaXterm.exe', {
        'ip': '127.0.0.1', 'user': username, 'port': 49153, 'password': password,
        'host_key_alias': '[192.0.2.10]:33226',
    })

    executable, flag, command = launches[0]
    assert (executable, flag) == ('MobaXterm.exe', '-newtab')
    lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    ssh = ['ssh', '-p', '49153', '-l', username, '-o', 'HostKeyAlias=[192.0.2.10]:33226', '--', '127.0.0.1']
    if password:
        assert list(lexer) == [
            'if', 'command', '-v', 'sshpass', '>', '/dev/null', '2', '>&', '1', '&&',
            'ssh-keygen', '-F', '[192.0.2.10]:33226', '>', '/dev/null', '2', '>&', '1', ';', 'then',
            f'SSHPASS={password}', 'exec', 'sshpass', '-e', *ssh[:-2], '-o', 'StrictHostKeyChecking=yes', *ssh[-2:],
            ';', 'else', 'exec', *ssh, ';', 'fi',
        ]
    else:
        assert list(lexer) == ['exec', *ssh]


def test_agent_ssh_relay_exposes_only_loopback_and_forwards_bytes(monkeypatch):
    from websockets.sync.server import serve

    def relay(ws):
        assert ws.request.path == '/api/pam/ws/local-terminal'
        assert ws.request.headers['Authorization'] == 'Bearer local-relay-synthetic'
        ws.send(json.dumps({'success': True, 'ip': '192.0.2.1', 'port': 33226, 'user': 'test'}))
        ws.send(b'SSH-2.0-test-relay\r\n')
        ws.send(ws.recv(timeout=3))

    launches = []
    monkeypatch.setattr(agent, '_launch_client', lambda *args: launches.append(args))
    with serve(relay, '127.0.0.1', 0) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        origin = f'http://127.0.0.1:{server.socket.getsockname()[1]}'
        agent._launch_relay_client(origin, 'local-relay-synthetic', 'standard', 'ssh')
        client_details = launches[0][-1]
        assert client_details['ip'] == '127.0.0.1'
        assert client_details['host_key_alias'] == '[192.0.2.1]:33226'
        with socket.create_connection(('127.0.0.1', client_details['port']), timeout=3) as client:
            with client.makefile('rb') as received:
                assert received.readline() == b'SSH-2.0-test-relay\r\n'
                client.sendall(b'local SSH bytes\n')
                assert received.readline() == b'local SSH bytes\n'


def test_agent_ssh_relay_requires_https_for_remote_backend(monkeypatch):
    monkeypatch.delenv('NEXORA_AGENT_ALLOWED_ORIGINS', raising=False)
    with pytest.raises(ValueError, match='trusted HTTPS'):
        agent._launch_relay_client('http://192.0.2.1', 'local-relay-synthetic', 'putty', 'putty.exe')
