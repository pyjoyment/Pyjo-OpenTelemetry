import Pyjo.Metrics
import Pyjo.OpenTelemetry.OTLP

from Pyjo.Test import *

import json
import math


# The messages of OTLP of the project OpenTelemetry read the requests of the exporter, with the fields and the types that
# they have
try:
    from google.protobuf.json_format import ParseDict
    from opentelemetry.proto.collector.metrics.v1.metrics_service_pb2 import ExportMetricsServiceRequest
except ImportError:
    plan(skip_all='opentelemetry-proto of the group test is required for this test')

metrics = Pyjo.Metrics.new(resource={'service.name': 'shop'})
reader = Pyjo.Metrics.Export.MetricReader.new()
metrics.add_reader(reader)
meter = metrics.meter('shop', '1.0', 'https://example.com/1', {'team': 'a'})
meter.create_counter('orders', unit='{order}', description='Orders.').add(3, {'a': 'b', 'l': [1, 2], 'f': 0.5})
meter.create_gauge('nan').set(math.nan)
meter.create_histogram('pay', explicit_bucket_boundaries_advisory=[0.5]).record(7)

encoded = json.loads(json.dumps(Pyjo.OpenTelemetry.OTLP.new().encode_metrics(reader.collect())))
request = ParseDict(encoded, ExportMetricsServiceRequest())

with subtest('Resource and scope'):
    resource_metrics = request.resource_metrics[0]
    attributes = {a.key: a.value.string_value for a in resource_metrics.resource.attributes}
    is_ok(attributes['service.name'], 'shop', 'resource')
    scope_metrics = resource_metrics.scope_metrics[0]
    got = (scope_metrics.scope.name, scope_metrics.scope.version, scope_metrics.schema_url)
    is_deeply_ok(got, ('shop', '1.0', 'https://example.com/1'), 'scope')
    is_ok(scope_metrics.scope.attributes[0].value.string_value, 'a', 'attribute of the scope')

with subtest('Metrics'):
    orders, nan, pay = scope_metrics.metrics
    is_deeply_ok((orders.name, orders.unit, orders.description), ('orders', '{order}', 'Orders.'), 'metric')
    is_deeply_ok((orders.sum.is_monotonic, orders.sum.aggregation_temporality), (True, 2), 'counter')
    point = orders.sum.data_points[0]
    is_ok(point.as_int, 3, 'value')
    ok(point.time_unix_nano >= point.start_time_unix_nano > 0, 'times')
    attributes = {a.key: a.value for a in point.attributes}
    is_deeply_ok([v.int_value for v in attributes['l'].array_value.values], [1, 2], 'list')
    is_ok(attributes['f'].double_value, 0.5, 'float')
    ok(math.isnan(nan.gauge.data_points[0].as_double), 'NaN')
    point = pay.histogram.data_points[0]
    got = (point.count, point.sum, list(point.bucket_counts), list(point.explicit_bounds), point.min, point.max)
    is_deeply_ok(got, (1, 7.0, [0, 1], [0.5], 7.0, 7.0), 'histogram')

done_testing()
