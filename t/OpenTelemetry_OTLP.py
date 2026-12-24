import Pyjo.Log
import Pyjo.Metrics
import Pyjo.OpenTelemetry
import Pyjo.OpenTelemetry.MetricReader
import Pyjo.OpenTelemetry.OTLP
import Pyjo.Promise

from Pyjo.Test import *

import gzip
import hashlib
import hmac
import math
import os
import sys

from unittest import mock


sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'lib'))

from Collector import Collector  # noqa: E402


# The variables of whoever runs the tests are not the ones of the tests
for name in [name for name in os.environ if name.startswith('OTEL_')]:
    del os.environ[name]


def collected(record=lambda meter: meter.create_counter('hits').add(1), **options):
    metrics = Pyjo.Metrics.new(resource={'service.name': 'shop'})
    reader = Pyjo.Metrics.Export.MetricReader.new()
    metrics.add_reader(reader)
    record(metrics.meter('test', **options))
    return reader.collect()


def logger():
    log, lines = Pyjo.Log.new(), []
    log.unsubscribe('message').on('message', lambda log, level, *args: lines.append(f'{level}: {" ".join(args)}'))
    return log, lines


def exported(otlp, data=None, **options):
    got = []
    promise = otlp.export_metrics_p(data if data is not None else collected(), **options)
    promise.then(lambda *args: got.append('sent'), lambda reason: got.append(str(reason))).wait()
    return got[0]


with subtest('Encoding'):

    def record(meter):
        meter.create_counter('orders', unit='{order}', description='Orders.').add(3, {'s': 'ż', 'b': True, 'i': 5})
        meter.create_up_down_counter('active').add(-1)
        meter.create_gauge('temperature').set(21.5, {'f': 1.5, 'list': ['a', 'b']})
        meter.create_gauge('nan').set(math.nan)
        meter.create_gauge('big').set(2**70)
        duration = meter.create_histogram('duration', unit='s', explicit_bucket_boundaries_advisory=[0.5, 1])
        duration.record(0.25)
        duration.record(4)

    data = collected(record, version='1.0', schema_url='https://example.com/1', attributes={'team': 'a'})
    request = Pyjo.OpenTelemetry.OTLP.new().encode_metrics(data)
    resource_metrics = request['resourceMetrics'][0]
    ok(
        {'key': 'service.name', 'value': {'stringValue': 'shop'}} in resource_metrics['resource']['attributes'],
        'resource',
    )
    scope_metrics = resource_metrics['scopeMetrics'][0]
    scope = {'name': 'test', 'version': '1.0', 'attributes': [{'key': 'team', 'value': {'stringValue': 'a'}}]}
    is_deeply_ok(scope_metrics['scope'], scope, 'scope')
    is_ok(scope_metrics['schemaUrl'], 'https://example.com/1', 'schema')

    encoded = {metric['name']: metric for metric in scope_metrics['metrics']}
    orders = encoded['orders']
    is_deeply_ok((orders['unit'], orders['description']), ('{order}', 'Orders.'), 'unit and description')
    is_deeply_ok((orders['sum']['isMonotonic'], orders['sum']['aggregationTemporality']), (True, 2), 'counter')
    point = orders['sum']['dataPoints'][0]
    is_ok(point['asInt'], '3', 'a 64-bit integer is a string')
    like_ok(point['timeUnixNano'], r'^\d{19}$', 'time')
    like_ok(point['startTimeUnixNano'], r'^\d{19}$', 'start time')
    attributes = [
        {'key': 'b', 'value': {'boolValue': True}},
        {'key': 'i', 'value': {'intValue': '5'}},
        {'key': 's', 'value': {'stringValue': 'ż'}},
    ]
    is_deeply_ok(sorted(point['attributes'], key=lambda a: a['key']), attributes, 'attributes')
    ok(encoded['active']['sum']['isMonotonic'] is False, 'up-down counter')

    point = encoded['temperature']['gauge']['dataPoints'][0]
    is_ok(point['asDouble'], 21.5, 'gauge')
    values = {'values': [{'stringValue': 'a'}, {'stringValue': 'b'}]}
    is_deeply_ok({a['key']: a['value'] for a in point['attributes']}['list'], {'arrayValue': values}, 'list')
    is_ok(encoded['nan']['gauge']['dataPoints'][0]['asDouble'], 'NaN', 'NaN')
    is_ok(encoded['big']['gauge']['dataPoints'][0]['asDouble'], float(2**70), 'more than 64 bits')

    histogram = encoded['duration']['histogram']
    is_ok(histogram['aggregationTemporality'], 2, 'histogram')
    point = histogram['dataPoints'][0]
    is_deeply_ok(point['bucketCounts'], ['1', '0', '1'], 'buckets')
    is_deeply_ok(point['explicitBounds'], [0.5, 1.0], 'bounds')
    got = [point[key] for key in ('count', 'sum', 'min', 'max')]
    is_deeply_ok(got, ['2', 4.25, 0.25, 4.0], 'count, sum, min and max')

with subtest('Export'):
    collector = Collector()
    log, lines = logger()
    otlp = Pyjo.OpenTelemetry.OTLP.new(endpoint=collector.endpoint, headers={'Api-Key': 'secret'}, log=log)
    singleton = Pyjo.Metrics.Export.MetricReader.new()
    Pyjo.Metrics.singleton.add_reader(singleton)
    is_ok(exported(otlp), 'sent', 'sent')
    names = [m.name for r in singleton.collect().resource_metrics for s in r.scope_metrics for m in s.metrics]
    ok('http.client.request.duration' not in names, 'the request is not in the metrics')
    singleton.shutdown()

    request = collector.requests[0]
    is_ok(request['path'], '/v1/metrics', 'path')
    is_ok(request['headers']['Content-Type'], 'application/json', 'content type')
    is_ok(request['headers']['Api-Key'], 'secret', 'header')
    version = Pyjo.OpenTelemetry.__version__
    is_ok(request['headers']['User-Agent'], f'OTel-OTLP-Exporter-Pyjoyment/{version}', 'user agent')
    is_ok(request['json']['resourceMetrics'][0]['scopeMetrics'][0]['metrics'][0]['name'], 'hits', 'metrics')

    otlp.compression = 'gzip'
    is_ok(exported(otlp), 'sent', 'compressed')
    is_ok(collector.requests[1]['headers']['Content-Encoding'], 'gzip', 'encoding')

    is_ok(exported(otlp, collected(lambda meter: None)), 'sent', 'without metrics')
    is_ok(len(collector.requests), 2, 'nothing is sent')
    is_deeply_ok(lines, [], 'no warnings')

with subtest('Partial success'):
    partial = {'partialSuccess': {'rejectedDataPoints': '2', 'errorMessage': 'too old'}}
    collector = Collector((200, partial, {}), (200, {'partialSuccess': {}}, {}))
    log, lines = logger()
    otlp = Pyjo.OpenTelemetry.OTLP.new(endpoint=collector.endpoint, log=log)
    is_ok(exported(otlp), 'sent', 'not sent again')
    is_ok(exported(otlp), 'sent', 'full success')
    is_ok(len(collector.requests), 2, 'requests')
    is_deeply_ok(lines, ['warn: OTLP export: 2 data points rejected: too old'], 'warning')

with subtest('Failures and retries'):
    collector = Collector((503, {}, {'Retry-After': '0'}), (429, {}, {'Retry-After': '0'}))
    otlp = Pyjo.OpenTelemetry.OTLP.new(endpoint=collector.endpoint)
    is_ok(exported(otlp), 'sent', 'sent again')
    is_ok(len(collector.requests), 3, 'three requests')
    ok(collector.requests[0]['body'] == collector.requests[2]['body'], 'the same request')

    collector = Collector((502, {}, {}))
    otlp = Pyjo.OpenTelemetry.OTLP.new(endpoint=collector.endpoint)
    is_ok(exported(otlp), 'sent', 'sent again after the backoff')

    collector = Collector((400, {'message': 'bad data'}, {}))
    otlp = Pyjo.OpenTelemetry.OTLP.new(endpoint=collector.endpoint)
    address = f'127.0.0.1:{collector.port}'
    is_ok(exported(otlp), f'OTLP export to {address} failed: 400 Bad Request: bad data', 'bad data')
    is_ok(len(collector.requests), 1, 'is not sent again')

    # A Status in Protobuf, as the Telemetry API of Google Cloud answers a request in JSON, and bodies that are none
    protobuf = {'Content-Type': 'application/x-protobuf'}
    for body, message in (
        (b'\x08\x03\x12\x08bad data', ': bad data'),
        (b'\x1a\x02ab\x12\xac\x02' + b'a' * 300, f': {"a" * 300}'),
        (b'\x09' + b'0' * 8 + b'\x15' + b'0' * 4 + b'\x12\x02ok', ': ok'),
        (b'\x08\x03', ''),
        (b'\x08', ''),
        (b'\xff', ''),
        (b'\x0b\x12\x02ok', ''),
        (b'', ''),
    ):
        collector = Collector((400, body, protobuf))
        otlp = Pyjo.OpenTelemetry.OTLP.new(endpoint=collector.endpoint)
        failed = f'OTLP export to 127.0.0.1:{collector.port} failed: 400 Bad Request'
        is_ok(exported(otlp), f'{failed}{message}', f'Protobuf of {len(body)} bytes')

    collector = Collector((503, {}, {'Retry-After': '0'}))
    otlp = Pyjo.OpenTelemetry.OTLP.new(endpoint=collector.endpoint)
    like_ok(exported(otlp, retry=False), r'failed: 503 Service Unavailable$', 'without a retry')

    collector = Collector((503, {}, {'Retry-After': '60'}))
    otlp = Pyjo.OpenTelemetry.OTLP.new(endpoint=collector.endpoint)
    like_ok(exported(otlp), r'failed: 503', 'a retry after the timeout')

    port = collector.port
    collector.daemon.stop()
    otlp = Pyjo.OpenTelemetry.OTLP.new(endpoint=f'http://127.0.0.1:{port}', timeout=0.3)
    like_ok(exported(otlp), rf'^OTLP export to 127\.0\.0\.1:{port} failed: .*\S\Z', 'no collector')

with subtest('Authorization'):
    # A signature of the body as it is sent, with a number of the attempt, as a time would be
    signed = []

    def signature(number, body):
        return hmac.new(b'secret', number.encode() + body, hashlib.sha256).hexdigest()

    async def sign(tx):
        await Pyjo.Promise.timer(0.01)
        signed.append(tx)
        number = str(len(signed))
        headers = tx.req.headers
        headers.header('X-Number', number).header('X-Signature', signature(number, tx.req.body))

    collector = Collector((503, {}, {'Retry-After': '0'}))
    otlp = Pyjo.OpenTelemetry.OTLP.new(endpoint=collector.endpoint, authorize=sign, headers={'Api-Key': 'secret'})
    is_ok(exported(otlp), 'sent', 'a coroutine function')
    is_deeply_ok([r['headers']['X-Number'] for r in collector.requests], ['1', '2'], 'called for each attempt')
    ok(signed[0] is not signed[1], 'each attempt is a request of its own')
    for request in collector.requests:
        got = request['headers']['X-Signature']
        is_ok(got, signature(request['headers']['X-Number'], request['body']), 'the signature is valid')
        is_ok(request['headers']['Api-Key'], 'secret', 'the header of the exporter')

    otlp.compression = 'gzip'
    is_ok(exported(otlp), 'sent', 'compressed')
    is_ok(signed[2].req.headers.header('Content-Encoding'), 'gzip', 'called after the compression')
    is_ok(gzip.decompress(signed[2].req.body), collector.requests[2]['body'], 'with the compressed body')
    got = collector.requests[2]['headers']['X-Signature']
    is_ok(got, signature('3', signed[2].req.body), 'the signature is of the compressed body')

    def token(tx):
        tx.req.headers.authorization = 'Bearer abc'

    collector = Collector()
    otlp = Pyjo.OpenTelemetry.OTLP.new(endpoint=collector.endpoint, authorize=token)
    is_ok(exported(otlp), 'sent', 'a function')
    otlp.authorize = lambda tx: Pyjo.Promise.timer(0.01).then(lambda *args: token(tx))
    is_ok(exported(otlp), 'sent', 'a promise')
    got = [request['headers']['Authorization'] for request in collector.requests]
    is_deeply_ok(got, ['Bearer abc'] * 2, 'token')

    def broken(tx):
        raise RuntimeError('no credentials')

    failed = f'OTLP export to 127.0.0.1:{collector.port} failed: the request is not authorized: '
    otlp.authorize = broken
    is_ok(exported(otlp), f'{failed}no credentials', 'an exception')
    otlp.authorize = lambda tx: Pyjo.Promise.reject('no token')
    is_ok(exported(otlp), f'{failed}no token', 'a rejected promise')
    otlp.authorize, otlp.timeout = lambda tx: Pyjo.Promise.new(), 0.1
    is_ok(exported(otlp), f'{failed}no time left', 'a promise that is not settled within the timeout')

    ended = []

    async def forever(tx):
        try:
            await Pyjo.Promise.timer(30)
        finally:
            ended.append(tx)

    otlp.authorize = forever
    is_ok(exported(otlp), f'{failed}no time left', 'a coroutine that does not end within the timeout')
    Pyjo.Promise.timer(0.01).wait()
    is_ok(len(ended), 1, 'is cancelled')
    is_ok(len(collector.requests), 2, 'nothing is sent')

with subtest('Most data points of a request'):

    def record(meter):
        orders = meter.create_counter('orders')
        for i in range(5):
            orders.add(i + 1, {'i': i})
        meter.create_gauge('temperature').set(21.5)
        duration = meter.create_histogram('duration', unit='s')
        for i in range(2):
            duration.record(i, {'i': i})

    # The metrics of the requests, as pairs of a name and the number of its data points
    def points(collector):
        return [
            [
                (metric['name'], len(next(value for value in metric.values() if isinstance(value, dict))['dataPoints']))
                for metric in request['json']['resourceMetrics'][0]['scopeMetrics'][0]['metrics']
            ]
            for request in collector.requests
        ]

    data = collected(record, version='1.0', schema_url='https://example.com/1')
    partial = {'partialSuccess': {'rejectedDataPoints': '1', 'errorMessage': 'too old'}}
    collector = Collector((200, {}, {}), (200, partial, {}), (200, partial, {}))
    log, lines = logger()
    otlp = Pyjo.OpenTelemetry.OTLP.new(endpoint=collector.endpoint, log=log, max_data_points=3)
    is_ok(exported(otlp, data), 'sent', 'sent')
    expected = [[('orders', 3)], [('orders', 2), ('temperature', 1)], [('duration', 2)]]
    is_deeply_ok(points(collector), expected, 'three requests')
    first, second, third = (request['json']['resourceMetrics'][0] for request in collector.requests)
    is_deeply_ok(second['resource'], first['resource'], 'the same resource')
    is_deeply_ok(second['scopeMetrics'][0]['scope'], {'name': 'test', 'version': '1.0'}, 'the same scope')
    is_ok(third['scopeMetrics'][0]['schemaUrl'], 'https://example.com/1', 'the same schema')
    sums = [part['scopeMetrics'][0]['metrics'][0]['sum'] for part in (first, second)]
    is_deeply_ok([(s['isMonotonic'], s['aggregationTemporality']) for s in sums], [(True, 2)] * 2, 'the same kind')
    got = [point['asInt'] for s in sums for point in s['dataPoints']]
    is_deeply_ok(got, ['1', '2', '3', '4', '5'], 'each data point once')
    is_deeply_ok(lines, ['warn: OTLP export: 1 data points rejected: too old'] * 2, 'warning of each request')

    for limit, requests in ((8, 1), (7, 2), (1, 8), (None, 1)):
        collector = Collector()
        otlp = Pyjo.OpenTelemetry.OTLP.new(endpoint=collector.endpoint, max_data_points=limit)
        is_ok(exported(otlp, data), 'sent', f'{limit} data points')
        is_ok(len(collector.requests), requests, 'requests')
    is_ok(otlp.export_metrics_p(collected(lambda meter: None)).wait(), None, 'without metrics')

    # Meters of their own in a request
    metrics = Pyjo.Metrics.new()
    reader = Pyjo.Metrics.Export.MetricReader.new()
    metrics.add_reader(reader)
    for name in ('a', 'b', 'c'):
        metrics.meter(name).create_counter('hits').add(1)
    collector = Collector()
    otlp = Pyjo.OpenTelemetry.OTLP.new(endpoint=collector.endpoint, max_data_points=2)
    is_ok(exported(otlp, reader.collect()), 'sent', 'meters')
    got = [
        [scope_metrics['scope']['name'] for scope_metrics in request['json']['resourceMetrics'][0]['scopeMetrics']]
        for request in collector.requests
    ]
    is_deeply_ok(got, [['a', 'b'], ['c']], 'scopes')

    # A request that fails does not stop the ones after it, and is sent again alone
    bad = (400, {'message': 'bad data'}, {})
    collector = Collector(bad, (503, {}, {'Retry-After': '0'}), (200, {}, {}), bad)
    otlp = Pyjo.OpenTelemetry.OTLP.new(endpoint=collector.endpoint, max_data_points=3)
    failed = f'OTLP export to 127.0.0.1:{collector.port} failed'
    is_ok(exported(otlp, data), f'{failed} for 2 of 3 requests: 400 Bad Request: bad data', 'two requests fail')
    is_deeply_ok(points(collector), [expected[0], expected[1], expected[1], expected[2]], 'every request is sent')

    collector = Collector(bad, (403, {}, {}))
    otlp = Pyjo.OpenTelemetry.OTLP.new(endpoint=collector.endpoint, max_data_points=3)
    like_ok(exported(otlp, data), r' for 2 of 3 requests: 400 Bad Request: bad data; 403 Forbidden$', 'both errors')

    calls = []

    def slow(tx):
        calls.append(tx)
        return Pyjo.Promise.timer(0.2) if len(calls) == 2 else None

    collector = Collector()
    otlp = Pyjo.OpenTelemetry.OTLP.new(endpoint=collector.endpoint, authorize=slow, max_data_points=3, timeout=0.15)
    like_ok(exported(otlp, data), r' for 2 of 3 requests: .*no time left', 'one timeout for all requests')
    is_ok(len(collector.requests), 1, 'only the first one is sent')

    throws_ok(lambda: Pyjo.OpenTelemetry.OTLP.new(max_data_points=0), ValueError, 'no data points')

with subtest('Environment'):
    otlp = Pyjo.OpenTelemetry.OTLP.new()
    is_ok(str(otlp.url), 'http://localhost:4318/v1/metrics', 'default')
    is_deeply_ok((otlp.headers, otlp.compression, otlp.timeout), ({}, 'none', 10), 'other defaults')

    env = {
        'OTEL_EXPORTER_OTLP_ENDPOINT': 'http://collector:4318/base/',
        'OTEL_EXPORTER_OTLP_HEADERS': 'api-key=a%20b, tenant = shop,broken',
        'OTEL_EXPORTER_OTLP_COMPRESSION': 'gzip',
        'OTEL_EXPORTER_OTLP_TIMEOUT': '2500',
        'OTEL_EXPORTER_OTLP_CERTIFICATE': 'ca.crt',
        'OTEL_EXPORTER_OTLP_CLIENT_CERTIFICATE': 'client.crt',
        'OTEL_EXPORTER_OTLP_CLIENT_KEY': 'client.key',
        'OTEL_EXPORTER_OTLP_PROTOCOL': 'http/json',
    }
    with mock.patch.dict(os.environ, env):
        log, lines = logger()
        otlp = Pyjo.OpenTelemetry.OTLP.new(log=log)
        is_ok(str(otlp.url), 'http://collector:4318/base/v1/metrics', 'base URL')
        is_deeply_ok(otlp.headers, {'api-key': 'a b', 'tenant': 'shop'}, 'headers')
        is_deeply_ok((otlp.compression, otlp.timeout), ('gzip', 2.5), 'compression and timeout')
        is_deeply_ok((otlp.ca, otlp.cert, otlp.key), ('ca.crt', 'client.crt', 'client.key'), 'TLS')
        is_deeply_ok(lines, [], 'known protocol')

        own = {
            'OTEL_EXPORTER_OTLP_METRICS_ENDPOINT': 'https://example.com/otlp',
            'OTEL_EXPORTER_OTLP_METRICS_HEADERS': 'a=b',
            'OTEL_EXPORTER_OTLP_METRICS_TIMEOUT': 'broken',
            'OTEL_EXPORTER_OTLP_METRICS_PROTOCOL': 'grpc',
        }
        with mock.patch.dict(os.environ, own):
            otlp = Pyjo.OpenTelemetry.OTLP.new(log=log)
            is_ok(str(otlp.url), 'https://example.com/otlp', 'the URL of the metrics as it is')
            is_deeply_ok(otlp.headers, {'a': 'b'}, 'headers of the metrics')
            is_ok(otlp.timeout, 10, 'default for a broken value')
            is_deeply_ok(
                lines, ['warn: OTLP is sent with the protocol http/json, not grpc of the environment'], 'warned'
            )

        otlp = Pyjo.OpenTelemetry.OTLP.new(compression='none', endpoint='http://other', headers={}, timeout=1)
        is_ok(str(otlp.url), 'http://other/v1/metrics', 'option')
        is_deeply_ok((otlp.compression, otlp.headers, otlp.timeout), ('none', {}, 1), 'options')

    throws_ok(lambda: Pyjo.OpenTelemetry.OTLP.new(compression='zstd'), ValueError, 'compression')
    throws_ok(lambda: Pyjo.OpenTelemetry.OTLP.new(endpoint='collector:4317'), ValueError, 'endpoint')

done_testing()
