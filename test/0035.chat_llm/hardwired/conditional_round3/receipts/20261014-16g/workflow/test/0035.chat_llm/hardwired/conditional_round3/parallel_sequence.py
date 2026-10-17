"""Owned worker cleanup with atomic registration and best-effort diagnostics.

Preserves the sealed runner's identity-checked shutdown. Start the telemetry
thread only after spawning: child signal-mask restoration runs before exec
with a single-threaded parent, avoiding preexec hooks in a threaded process.
"""
from __future__ import annotations
import json
import signal
import subprocess
import threading
import time
import run_linux_pipeline as shared

INTERRUPTS = {signal.SIGINT, signal.SIGTERM, signal.SIGHUP}


def diagnostic(path, value):
    try:
        shared.write_json(path, value)
    except OSError:
        # A full disk must not prevent checking and stopping every owned PID.
        pass


def parallel_commands(commands, directory, cgroup, shared_parent, engine,
                      container, translate, guard, container_python):
    stop = threading.Event()
    monitor = threading.Thread(target=shared.telemetry,
        args=(stop, directory, cgroup, shared_parent), daemon=True)
    records, handles = [], []
    monitoring = False
    try:
        for label, arguments in commands:
            handle = (directory / (label + '.log')).open('w')
            handles.append(handle)
            record = directory / (label + '.worker.json')
            if threading.active_count() != 1:
                raise RuntimeError('Worker spawning requires a single-threaded launcher')
            previous_mask = signal.pthread_sigmask(signal.SIG_BLOCK, INTERRUPTS)
            try:
                process = subprocess.Popen(
                    arguments + ['--worker-pid-file', translate(record)],
                    stdout=handle, stderr=subprocess.STDOUT,
                    preexec_fn=lambda: signal.pthread_sigmask(signal.SIG_SETMASK, previous_mask))
                # Pending interrupts cannot run until this owned child is tracked.
                records.append((label, process, record))
            finally:
                signal.pthread_sigmask(signal.SIG_SETMASK, previous_mask)
        monitor.start()
        monitoring = True
        codes = {label: process.wait() for label, process, _ in records}
        shared.write_json(directory / 'exit-status.json', codes)
        if any(codes.values()):
            raise RuntimeError('A bounded worker failed; consult its preserved log: ' + json.dumps(codes))
    except BaseException:
        for interrupt in INTERRUPTS:
            signal.signal(interrupt, signal.SIG_IGN)
        cleanup = {}
        for label, process, record in records:
            deadline = time.monotonic() + 30.
            while not record.exists() and process.poll() is None and time.monotonic() < deadline:
                time.sleep(.1)
            if record.exists():
                command = [engine, 'exec', container, container_python, translate(guard),
                           '--stop-worker', translate(record), '--wait-seconds', '30']
                # Retain the pipeline lock until identity-checked exit is known.
                while True:
                    try:
                        receipt = json.loads(shared.output(command))
                        if receipt.get('exited') is False:
                            receipt = json.loads(shared.output(command + ['--force']))
                        cleanup[label] = receipt
                        diagnostic(directory / 'interruption-cleanup.json', cleanup)
                        if receipt.get('exited') is not False:
                            break
                    except (subprocess.SubprocessError, OSError, ValueError) as error:
                        cleanup[label] = dict(exit_not_confirmed=True, error=str(error))
                        diagnostic(directory / 'interruption-cleanup.json', cleanup)
                        try:
                            if not shared.inspect(engine, container)['State']['Running']:
                                cleanup[label] = dict(exited=True, container_stopped=True)
                                diagnostic(directory / 'interruption-cleanup.json', cleanup)
                                break
                        except (subprocess.SubprocessError, OSError, ValueError):
                            pass
                    time.sleep(5.)
            process.wait()
        diagnostic(directory / 'interruption-cleanup.json', cleanup)
        raise
    finally:
        stop.set()
        if monitoring:
            monitor.join(timeout=10.)
        for handle in handles:
            handle.close()
