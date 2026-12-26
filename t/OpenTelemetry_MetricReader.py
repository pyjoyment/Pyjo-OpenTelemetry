import Pyjo.IOLoop
import Pyjo.Log
import Pyjo.Metrics
import Pyjo.OpenTelemetry.MetricReader
import Pyjo.OpenTelemetry.OTLP
import Pyjo.Promise

from Pyjo.Test import *

import os
import sys
import threading

from unittest import mock


sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'lib'))

import Collector  # noqa: E402


for name in [name for name in os.environ if name.startswith('OTEL_')]:
    del os.environ[name]


def application(collector, interval=0.2, resource=None, **options):
    metrics = Pyjo.Metrics.new(resource=resource)
    exporter = Pyjo.OpenTelemetry.OTLP.new(endpoint=collector.endpoint, **options)
    reader = Pyjo.OpenTelemetry.MetricReader.new(exporter=exporter, interval=interval)
    metrics.add_reader(reader)
    return reader, metrics.meter('test').create_counter('hits')


def value(request):
    return Collector.metrics(request)['hits']['sum']['dataPoints'][0]['asInt']


with subtest('One export'):
    collector = Collector.Collector()
    reader, hits = application(collector)
    hits.add(1)
    reader.export_p().wait()
    is_ok(value(collector.requests[0]), '1', 'metrics')
    instance = Collector.resource(collector.requests[0])['service.instance.id']
    like_ok(instance, r'^[0-9a-f]{8}-[0-9a-f-]{27}$', 'instance')
    reader.export_p().wait()
    is_ok(Collector.resource(collector.requests[1])['service.instance.id'], instance, 'the same one')

    reader, hits = application(collector, resource={'service.instance.id': 'pod-1'})
    hits.add(1)
    reader.export_p().wait()
    is_ok(Collector.resource(collector.requests[2])['service.instance.id'], 'pod-1', 'the one of the resource')

with subtest('Periodic export'):
    collector = Collector.Collector()
    reader, hits = application(collector)
    hits.add(1)
    is_ok(reader.start(), reader, 'chained')
    reader.start()
    Pyjo.Promise.timer(0.1).wait()
    is_ok(len(collector.requests), 0, 'not at the start')
    Pyjo.Promise.timer(0.6).wait()
    count = len(collector.requests)
    ok(2 <= count <= 4, 'exports')
    hits.add(1)
    reader.stop_p().wait()
    is_ok(len(collector.requests), count + 1, 'the last export')
    is_ok(value(collector.requests[-1]), '2', 'with the last metrics')
    reader.stop_p().wait()
    Pyjo.Promise.timer(0.3).wait()
    is_ok(len(collector.requests), count + 1, 'stopped')

with subtest('Failures'):
    collector = Collector.Collector((400, {}, {}))
    log, lines = Pyjo.Log.new(), []
    log.unsubscribe('message').on('message', lambda log, level, *args: lines.append(f'{level}: {" ".join(args)}'))
    reader, hits = application(collector, log=log)
    hits.add(1)
    reader.start()
    Pyjo.Promise.timer(0.5).wait()
    is_ok(len(lines), 1, 'one warning')
    like_ok(lines[0], r'^warn: OTLP export to 127\.0\.0\.1:\d+ failed: 400 Bad Request$', 'warning')
    ok(len(collector.requests) > 1, 'the next one is sent')
    collector.daemon.stop()
    settled = []
    reader.stop_p().then(lambda *args: settled.append(True)).wait()
    is_deeply_ok(settled, [True], 'stop_p is fulfilled without a collector')
    is_ok(len(lines), 2, 'with a warning')

    # A reason without a text, as the one of a coroutine that is cancelled
    with mock.patch.object(
        reader.exporter, 'export_metrics_p', lambda *args, **kwargs: Pyjo.Promise.reject(TimeoutError())
    ):
        reader.start().stop_p().wait()
    is_ok(lines[-1], 'warn: OTLP export failed: TimeoutError', 'the name of the reason')

with subtest('Threads'):
    collector = Collector.Collector()
    reader, hits = application(collector, interval=0.4)
    hits.add(1)
    stopped, started = threading.Event(), threading.Barrier(3)
    errors = []

    def worker():
        try:
            reader.start()
            started.wait(10)

            def stop(loop):
                if stopped.is_set():
                    loop.stop()

            Pyjo.IOLoop.recurring(0.05, stop)
            Pyjo.IOLoop.start()
            reader.stop_p().wait()
        except BaseException as e:
            errors.append(e)

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    started.wait(10)
    Pyjo.Promise.timer(1).wait()
    count = len(collector.requests)
    ok(1 <= count <= 3, 'one export in an interval for all of the threads')
    stopped.set()
    Pyjo.Promise.timer(0.6).wait()
    for thread in threads:
        thread.join(10)
    is_deeply_ok(errors, [], 'no errors')
    ok(len(collector.requests) - count <= 2, 'the last thread sends the last export')
    ok(len(collector.requests) > count, 'sent')


# The instance of the service that the metrics of a reader have
def instance_id(reader):
    return reader.collect().resource_metrics[0].resource.attributes['service.instance.id']


with subtest('Processes'):
    collector = Collector.Collector()
    reader, hits = application(collector)
    hits.add(1)
    instance = instance_id(reader)
    ok(instance, 'instance')
    is_ok(instance_id(reader), instance, 'the same one')
    with mock.patch.object(os, 'getpid', return_value=1):
        isnt_ok(instance_id(reader), instance, 'an instance of its own in a fork')
        is_deeply_ok(reader._timers, {}, 'without the timers of the parent')

with subtest('Instance'):
    # The environments of AWS Lambda that SnapStart restores, as copies of the state of one initialization
    with mock.patch('uuid.uuid4', side_effect=AssertionError):
        reader = Pyjo.OpenTelemetry.MetricReader.new()
        metrics = Pyjo.Metrics.new().add_reader(reader)
    ok(metrics.recording, 'no instance before the first metrics')

with subtest('Interval'):
    is_ok(Pyjo.OpenTelemetry.MetricReader.new().interval, 60, 'default')
    with mock.patch.dict(os.environ, {'OTEL_METRIC_EXPORT_INTERVAL': '1500'}):
        is_ok(Pyjo.OpenTelemetry.MetricReader.new().interval, 1.5, 'environment')
        is_ok(Pyjo.OpenTelemetry.MetricReader.new(interval=5).interval, 5, 'option')
    throws_ok(lambda: Pyjo.OpenTelemetry.MetricReader.new(interval=0), ValueError, 'not positive')

done_testing()
