import Pyjo.IOLoop
import Pyjo.Metrics

from Pyjo.Test import *

import os
import sys

from unittest import mock


sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'lib'))

import Collector  # noqa: E402


for name in [name for name in os.environ if name.startswith('OTEL_')]:
    del os.environ[name]


# The examples of the documentation of the modules, as t/docs of Pyjoyment checks the documentation of each module
with subtest('Pyjo.OpenTelemetry'):
    import Pyjo.OpenTelemetry.MetricReader

    collector = Collector.Collector()
    with mock.patch.dict(os.environ, {'OTEL_EXPORTER_OTLP_ENDPOINT': collector.endpoint}):
        metrics = Pyjo.Metrics.new(resource={'service.name': 'shop'})
        reader = Pyjo.OpenTelemetry.MetricReader.new()
        metrics.add_reader(reader)

        orders = metrics.meter('shop').create_counter('shop.orders', unit='{order}')
        orders.add(1, {'status': 'paid'})

        # At the end of a script
        reader.export_p().wait()
    ok('shop.orders' in Collector.metrics(collector.requests[0]), 'sent')
    is_ok(Collector.resource(collector.requests[0])['service.name'], 'shop', 'resource')

with subtest('Pyjo.OpenTelemetry.OTLP'):
    from Pyjo.OpenTelemetry.OTLP import OTLP

    otlp = OTLP(endpoint='http://collector:4318')
    is_ok(str(otlp.url), 'http://collector:4318/v1/metrics', 'class')

    # Or import the module, as in Google Python Style Guide

    import Pyjo.OpenTelemetry.OTLP

    otlp = Pyjo.OpenTelemetry.OTLP.new(endpoint=collector.endpoint, compression='gzip')

    # Send the metrics that a reader of Pyjo.Metrics has collected
    otlp.export_metrics_p(reader.collect()).wait()
    is_ok(len(collector.requests), 2, 'sent')

    async def token_p():
        return 'abc'

    async def authorize(tx):
        tx.req.headers.authorization = f'Bearer {await token_p()}'

    otlp = Pyjo.OpenTelemetry.OTLP.new(endpoint=collector.endpoint, authorize=authorize, max_data_points=200)
    otlp.export_metrics_p(reader.collect()).wait()
    is_ok(collector.requests[2]['headers']['Authorization'], 'Bearer abc', 'authorized')
    is_ok(Pyjo.OpenTelemetry.OTLP.milliseconds('1500', 60), 1.5, 'milliseconds')
    is_ok(Pyjo.OpenTelemetry.OTLP.milliseconds(None, 60), 60, 'default')

with subtest('Pyjo.OpenTelemetry.MetricReader'):
    from Pyjo.OpenTelemetry.MetricReader import MetricReader

    reader = MetricReader()
    is_ok(reader.interval, 60, 'class')

    # Or import the module, as in Google Python Style Guide

    import Pyjo.OpenTelemetry.MetricReader

    reader = Pyjo.OpenTelemetry.MetricReader.new(exporter=otlp, interval=0.1)
    metrics.add_reader(reader)

    # Export the metrics every 15 seconds while the event loop runs
    reader.start()
    Pyjo.IOLoop.timer(0.35, lambda loop: loop.stop())
    Pyjo.IOLoop.start()
    ok(len(collector.requests) > 3, 'periodic export')
    reader.stop_p().wait()

done_testing()
