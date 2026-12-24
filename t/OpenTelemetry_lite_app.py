import Pyjo.IOLoop
import Pyjo.Metrics
import Pyjo.OpenTelemetry.MetricReader
import Pyjo.Promise
import Pyjo.Server.Daemon
import Pyjo.UserAgent
import Pyjoyment

from Pyjo.File import tempdir
from Pyjo.Test import *

import os
import random
import re
import signal
import socket
import subprocess
import sys

from unittest import mock


sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'lib'))

import Collector  # noqa: E402


for name in [name for name in os.environ if name.startswith('OTEL_')]:
    del os.environ[name]


# An application with metrics of its own, as the ones of the singleton are those of every application of the process
def application(**options):
    app = Pyjoyment.new()
    app.log.level = 'fatal'
    app.metrics = Pyjo.Metrics.new()
    return app, app.plugin('OpenTelemetry', **options)


with subtest('Options'):
    app, reader = application(
        compression='gzip', endpoint='http://collector:4318', headers={'a': 'b'}, interval=15, timeout=5
    )
    isa_ok(reader, Pyjo.OpenTelemetry.MetricReader.object, 'the plugin returns the reader')
    ok(app.metrics.recording, 'the metrics record')
    is_deeply_ok((reader.exporter.authorize, reader.exporter.max_data_points), (None, None), 'defaults')
    otlp = reader.exporter
    is_ok(str(otlp.url), 'http://collector:4318/v1/metrics', 'endpoint')
    is_deeply_ok((otlp.compression, otlp.headers, otlp.timeout), ('gzip', {'a': 'b'}, 5), 'exporter')
    is_ok(reader.interval, 15, 'interval')
    is_ok(otlp.log, app.log, 'the log of the application')

    authorize = lambda tx: None  # noqa: E731
    app, reader = application(authorize=authorize, max_data_points=200)
    is_deeply_ok((reader.exporter.authorize, reader.exporter.max_data_points), (authorize, 200), 'backend of a cloud')

    metrics = Pyjo.Metrics.new()
    app, reader = application(metrics=metrics)
    ok(metrics.recording and not app.metrics.recording, 'other metrics')

with subtest('Disabled'):
    for env in (
        {'OTEL_SDK_DISABLED': 'true'},
        {'OTEL_METRICS_EXPORTER': 'none'},
        {'OTEL_METRICS_EXPORTER': 'prometheus'},
    ):
        with mock.patch.dict(os.environ, env):
            app, reader = application()
            ok(reader is None and not app.metrics.recording, f'{env}')
    with mock.patch.dict(os.environ, {'OTEL_SDK_DISABLED': 'false', 'OTEL_METRICS_EXPORTER': 'otlp, prometheus'}):
        ok(application()[1] is not None, 'not disabled')

with subtest('Lifespan in an event loop that runs, as of an ASGI server'):
    collector = Collector.Collector()
    app, reader = application(endpoint=collector.endpoint, interval=0.2)
    app.metrics.meter('test').create_counter('hits').add(1)
    app.server(Pyjo.Server.Daemon.new(app=app))
    is_deeply_ok(reader._timers, {}, 'not before the event loop runs')

    async def lifespan():
        # The first step runs before the event loop
        await Pyjo.Promise.timer(0)
        app.server(Pyjo.Server.Daemon.new(app=app))
        await Pyjo.Promise.timer(0.5)
        await app.server_stopped(Pyjo.Server.Daemon.new(app=app))

    Pyjo.Promise.new(lifespan()).wait()
    ok(len(collector.requests) >= 2, 'periodic exports and the last one')
    is_deeply_ok(reader._timers, {}, 'stopped')

SCRIPT = """
import Pyjoyment.Lite
from Pyjoyment.Lite import *

app.log.level = 'warn'
plugin('OpenTelemetry')

@get('/')
def index(c):
    c.render(text='Hello!')

app.start()
"""


# A port below the ephemeral ones of the systems, which no socket takes by itself until the server listens on it
def free_port():
    while True:
        port = random.randrange(20000, 30000)
        try:
            with socket.socket() as sock:
                sock.bind(('127.0.0.1', port))
        except OSError:
            continue
        return port


# A server in a process of its own, which gets requests, and stops gracefully after the first exports
def server(command, *args, env=None):
    collector = Collector.Collector()
    port = free_port()
    env = {
        **os.environ,
        'OTEL_EXPORTER_OTLP_ENDPOINT': collector.endpoint,
        'OTEL_METRIC_EXPORT_INTERVAL': '1000',
        'OTEL_SERVICE_NAME': 'shop',
        'PYJO_ASYNCIO_SLOW_CALLBACK': '10',
        **(env or {}),
    }
    dir = tempdir()
    script = dir.child('myapp.py').spew(SCRIPT)
    args = [sys.executable, str(script), command, '-l', f'http://127.0.0.1:{port}', *args]
    if command == 'prefork':
        args += ['-P', str(dir.child('prefork.pid'))]
    process = subprocess.Popen(args, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    ua = Pyjo.UserAgent.new(ioloop=Pyjo.IOLoop.singleton)
    codes = []

    async def requests():
        for _ in range(100):
            try:
                codes.append((await ua.get_p(f'http://127.0.0.1:{port}/')).res.code)
                if len(codes) == 5:
                    break
            except Exception:
                await Pyjo.Promise.timer(0.1)
        await Pyjo.Promise.timer(1.5)
        ua.close()
        process.send_signal(signal.SIGTERM)
        for _ in range(100):
            if process.poll() is not None:
                break
            await Pyjo.Promise.timer(0.1)

    Pyjo.Promise.new(requests()).wait()
    if process.poll() is None:
        process.kill()
    output = re.sub(r'(?m)^Web application available at .*\n', '', process.communicate()[0])
    return codes, collector.requests, output


# The requests that each instance of the service has counted in its last export
def counted(requests):
    counts = {}
    for request in requests:
        metric = Collector.metrics(request).get('http.server.request.duration')
        if metric is not None:
            points = metric['histogram']['dataPoints']
            counts[Collector.resource(request)['service.instance.id']] = sum(int(p['count']) for p in points)
    return counts


with subtest('Servers'):
    if sys.platform == 'win32':
        skip('no TERM of a process on Windows', 1)
    else:
        for command, args, instances in (('daemon', (), 1), ('prethread', ('-w', '2'), 1), ('prefork', ('-w', '2'), 2)):
            if (
                command == 'prefork'
                and sys.platform == 'darwin'
                and getattr(sys, 'pypy_translation_info', {}).get('translation.jit')
            ):
                skip('PyPy with its JIT on macOS: the child of a fork fails', 1)
                continue
            codes, requests, output = server(command, *args)
            is_deeply_ok(codes, [200] * 5, f'{command}: requests')
            is_ok(sum(counted(requests).values()), 5, f'{command}: counted once')
            ids = {Collector.resource(request)['service.instance.id'] for request in requests}
            is_ok(len(ids), instances, f'{command}: instances of the service')
            is_ok(
                {Collector.resource(request)['service.name'] for request in requests}, {'shop'}, f'{command}: service'
            )
            is_ok(output, '', f'{command}: no warnings')

            if command == 'prefork':
                env = {'OTEL_RESOURCE_ATTRIBUTES': 'service.instance.id=pod-1'}
                codes, requests, output = server(command, *args, env=env)
                like_ok(output, r'\[warn\] The workers have the same service\.instance\.id', 'the same instance')

done_testing()
