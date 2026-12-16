"""Opt-in Docker integration and isolation tests for a trusted local host."""
import os
import shutil
import subprocess

import pytest

from scripts.oj_judge import run_case


pytestmark = pytest.mark.skipif(
    os.environ.get('RUN_DOCKER_JUDGE_TESTS') != '1' or not shutil.which('docker'),
    reason='requires explicit Docker integration opt-in',
)


@pytest.mark.parametrize('code,verdict', [
    ('a,b=map(int,input().split());print(a+b)', 'AC'),
    ('print(99)', 'WA'),
    ('raise ValueError("demo")', 'RE'),
    ('while True: pass', 'TLE'),
    ('print("a"*100000)', 'OLE'),
    ('import os;print(os.getuid())', 'WA'),
])
def test_real_sandbox(code, verdict):
    assert run_case(code, {'input': '2 3\n', 'output': '5\n'}) == verdict


def test_isolation_non_root():
    assert run_case('import os; print(os.getuid())',
                    {'input': '', 'output': '65534\n'}) == 'AC'


def test_isolation_no_network():
    code = """
import socket
try:
    socket.create_connection(('1.1.1.1', 53), timeout=.3)
    print('NETWORK')
except OSError as e:
    print('ISOLATED' if e.errno in (101, 100) else 'OTHER')
"""
    assert run_case(code, {'input': '', 'output': 'ISOLATED\n'}) == 'AC'


def test_isolation_readonly_root_and_tmpfs():
    code = """
try:
    open('/etc/probe', 'w').write('x')
    print('WRITABLE')
except OSError:
    try:
        open('/tmp/probe', 'w').write('x')
        print('ROOT_RO_TMP_RW')
    except OSError:
        print('TMP_BLOCKED')
"""
    assert run_case(code, {'input': '', 'output': 'ROOT_RO_TMP_RW\n'}) == 'AC'


def test_isolation_capabilities_and_no_new_privileges():
    code = """
status = open('/proc/self/status').read().splitlines()
cap = any(line.startswith('CapEff:') and line.split()[1] == '0000000000000000' for line in status)
nopriv = 'NoNewPrivs:\\t1' in status
print('YES' if cap and nopriv else 'NO')
"""
    assert run_case(code, {'input': '', 'output': 'YES\n'}) == 'AC'


def test_isolation_no_docker_socket_or_host_mount():
    code = """
import os
print('ISOLATED' if not os.path.exists('/var/run/docker.sock') and not os.path.exists('/mnt/d') else 'LEAK')
"""
    assert run_case(code, {'input': '', 'output': 'ISOLATED\n'}) == 'AC'


def test_memory_limit_kills_oversized_allocation():
    assert run_case('x=bytearray(256*1024*1024);print(len(x))',
                    {'input': '', 'output': '268435456\n'}) == 'RE'


def test_pid_limit_blocks_thread_explosion():
    code = """
import threading, time
try:
    threads = [threading.Thread(target=time.sleep, args=(.2,)) for _ in range(40)]
    for thread in threads:
        thread.start()
    print('UNLIMITED')
except RuntimeError:
    print('LIMITED')
"""
    assert run_case(code, {'input': '', 'output': 'LIMITED\n'}) == 'AC'


def test_timeout_cleans_container():
    assert run_case('while True: pass', {'input': '', 'output': ''}) == 'TLE'
    names = subprocess.check_output(
        ['docker', 'ps', '-a', '--format', '{{.Names}}'], text=True
    ).splitlines()
    assert not any(name.startswith('fba-oj-') for name in names)
