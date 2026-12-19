"""Exercise paid-expiry contention in an already prepared disposable PG fixture.

This script never initializes PostgreSQL, runs migrations, or contacts providers.
Run only on POSIX with an existing local, isolated fixture; see --help.
"""
import argparse
from contextlib import ExitStack, contextmanager
import os
from pathlib import Path
import re
import select
import shutil
import stat
import subprocess
from time import monotonic, sleep
from uuid import uuid4


NONCE = re.compile(r"[0-9a-f]{32}")
PREFIX = "egx_paid_expiry_fixture_"
MARKER = "paid-expiry disposable fixture "
TIMEOUT_SECONDS = 3


def fixture_identity(nonce):
    if NONCE.fullmatch(nonce) is None:
        raise ValueError("Fixture nonce must be exactly 32 lowercase hex digits")
    return PREFIX + nonce, MARKER + nonce


def validate_socket_host(host):
    if re.fullmatch(r"/[A-Za-z0-9_./-]+", host) is None:
        raise ValueError("Unix socket host contains unsupported characters")
    return host


def require_local_socket(directory, port):
    if os.name != "posix":
        raise RuntimeError("Requires a preconfigured POSIX PostgreSQL Unix-socket fixture")
    if not 1 <= port <= 65535:
        raise ValueError("Port out of range")
    directory = Path(directory)
    if not directory.is_absolute():
        raise ValueError("Socket directory must be an absolute local path")
    directory = directory.resolve(strict=True)
    # libpq decodes commas as separate hosts; never allow a fallback host.
    validate_socket_host(str(directory))
    info = directory.stat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise ValueError("Socket directory must belong to this OS user and have no group/world access")
    socket_info = (directory / f".s.PGSQL.{port}").lstat()
    if not stat.S_ISSOCK(socket_info.st_mode) or socket_info.st_uid != os.geteuid():
        raise ValueError("Only an owned Unix-domain socket is permitted")
    return directory


def connection_args(psql, directory, port, database, app):
    argv = [
        str(psql), "-X", "-w", "-qAt", "-v", "ON_ERROR_STOP=1",
        "--host", validate_socket_host(str(directory)), "--port", str(port),
        "--dbname", database, "--username", "service_role",
    ]
    # None of the caller's PG*, app, proxy, or credential variables are inherited.
    env = {
        "PGCONNECT_TIMEOUT": "2",
        "PGAPPNAME": app,
        "PGPASSFILE": "/dev/null",
        "PGSERVICEFILE": "/dev/null",
        "PGOPTIONS": "-c statement_timeout=6500 -c lock_timeout=6000 -c idle_in_transaction_session_timeout=8000",
        "LC_ALL": "C",
    }
    return argv, env


class Psql:
    def __init__(self, argv, env):
        self.process = subprocess.Popen(
            argv, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, shell=False, bufsize=0,
        )
        self.buffer = bytearray()

    def send(self, sql):
        payload = (sql + "\n").encode("utf-8")
        self.process.stdin.write(payload)
        self.process.stdin.flush()

    def result(self):
        deadline = monotonic() + TIMEOUT_SECONDS
        fd = self.process.stdout.fileno()
        while b"\n" not in self.buffer:
            remaining = deadline - monotonic()
            if remaining <= 0 or not select.select([fd], [], [], remaining)[0]:
                raise RuntimeError("Timed out waiting for the local psql fixture")
            chunk = os.read(fd, 4096)
            if not chunk:
                raise RuntimeError("Local psql returned no result; check fixture setup")
            self.buffer.extend(chunk)
            if len(self.buffer) > 65_536:
                raise RuntimeError("Unexpectedly large local psql output")
        line, _, rest = self.buffer.partition(b"\n")
        self.buffer = bytearray(rest)
        return line.decode("utf-8")

    def query(self, sql):
        self.send(sql)
        return self.result()

    def close(self):
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=2)
        self.process.stdin.close()
        self.process.stdout.close()


def expect(actual, expected, case):
    if actual != expected:
        raise RuntimeError(f"{case} failed in the disposable fixture")


def prove_fixture(session, nonce):
    db, marker = fixture_identity(nonce)  # constrained literal characters
    proof = session.query(
        "select current_database() = '" + db + "'"
        " and current_user = 'service_role'"
        " and inet_server_addr() is null and inet_client_addr() is null"
        " and coalesce((select shobj_description(oid, 'pg_database')"
        " from pg_database where datname = current_database()) = '" + marker + "', false)"
        " and to_regprocedure('public.claim_paid_expiry_delivery(uuid,integer)') is not null"
        " and to_regprocedure('public.finish_paid_expiry_delivery(uuid,integer,text,timestamptz)') is not null;"
    )
    expect(proof, "t", "local disposable database proof")
    return int(session.query("select pg_backend_pid();"))


def wait_for_lock(holder, contender_pid):
    until = monotonic() + TIMEOUT_SECONDS
    while monotonic() < until:
        holder.query("select pg_stat_clear_snapshot();")
        if holder.query(
            "select exists(select 1 from pg_stat_activity "
            f"where pid = {contender_pid:d} and wait_event_type = 'Lock' "
            "and pg_backend_pid() = any(pg_blocking_pids(pid)));"
        ) == "t":
            return
        sleep(0.03)
    raise RuntimeError("Second backend did not demonstrably wait for a PostgreSQL lock")


def race(holder, contender, contender_pid, left_sql, right_sql, left_result, right_result):
    holder.send("begin;")
    expect(holder.query(left_sql), left_result, "first contender")
    contender.send(right_sql)
    wait_for_lock(holder, contender_pid)
    holder.send("commit;")
    expect(contender.result(), right_result, "blocked contender after first commit")


def exercise(holder, contender, contender_pid):
    key = str(uuid4())
    claim = f"select public.claim_paid_expiry_delivery('{key}', 2);"
    race(holder, contender, contender_pid, claim, claim, "1", "0")

    expect(holder.query(
        f"select public.finish_paid_expiry_delivery('{key}', 1, 'retryable', "
        "clock_timestamp() + interval '750 milliseconds');"
    ), "t", "explicitly retryable first attempt")
    until = monotonic() + TIMEOUT_SECONDS
    while holder.query(
        "select retry_after <= clock_timestamp() from public.paid_expiry_delivery_outbox "
        f"where delivery_key = '{key}';"
    ) != "t":
        if monotonic() >= until:
            raise RuntimeError("Fixture retry did not become due")
        sleep(0.03)
    race(holder, contender, contender_pid, claim, claim, "2", "0")

    left = f"select public.finish_paid_expiry_delivery('{key}', 2, 'unknown');"
    right = f"select public.finish_paid_expiry_delivery('{key}', 2, 'sent');"
    race(holder, contender, contender_pid, left, right, "t", "f")
    expect(contender.query(claim), "0", "ambiguous delivery cannot be reclaimed")
    expect(holder.query(
        "select state || ':' || attempts from public.paid_expiry_delivery_outbox "
        f"where delivery_key = '{key}';"
    ), "unknown:2", "persisted terminal state")


@contextmanager
def client(argv, env):
    session = Psql(argv, env)
    try:
        yield session
    finally:
        session.close()


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog=(
            "Prerequisites: an existing isolated POSIX PostgreSQL fixture, service_role login "
            "over its private Unix socket, outbox RPCs already present, and database name "
            + PREFIX + "<nonce> with COMMENT '" + MARKER + "<nonce>'. "
            "This harness never provisions it. Writes one random fixture-only row and leaves it "
            "in the disposable database for inspection; it does not perform cleanup SQL."
        ),
    )
    parser.add_argument("--socket-dir", required=True)
    parser.add_argument("--port", type=int, default=5432)
    parser.add_argument("--fixture-nonce", required=True)
    parser.add_argument("--execute-fixture", action="store_true")
    options = parser.parse_args(argv)
    if not options.execute_fixture:
        parser.error("explicit --execute-fixture is required; nothing was opened")
    database, _ = fixture_identity(options.fixture_nonce)
    directory = require_local_socket(options.socket_dir, options.port)
    psql = shutil.which("psql")
    if not psql:
        raise RuntimeError("No installed psql; no installation was attempted")
    with ExitStack() as stack:
        holder = stack.enter_context(client(*connection_args(psql, directory, options.port, database, "expiry-fixture-a")))
        contender = stack.enter_context(client(*connection_args(psql, directory, options.port, database, "expiry-fixture-b")))
        first_pid = prove_fixture(holder, options.fixture_nonce)
        second_pid = prove_fixture(contender, options.fixture_nonce)
        if first_pid == second_pid:
            raise RuntimeError("Independent PostgreSQL backends are required")
        exercise(holder, contender, second_pid)
    print("PASS: real PostgreSQL first claim, retry claim, and exact finish CAS contention")


if __name__ == "__main__":
    main()

