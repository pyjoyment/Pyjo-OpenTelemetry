import Pyjo.OpenTelemetry.OTLP
import Pyjo.Test.Pyjo

from Pyjo.File import curfile
from Pyjo.Test import *


# The example, which README.md and the documentation include, as an application of its script, whose metrics are read
# without a collector
with subtest('shop.py'):
    t = Pyjo.Test.Pyjo.new(curfile().dirname().sibling('examples', 'shop.py'))
    t.post_ok('/orders', json={'amount': 42}).status_is(201).json_is('/paid', True)
    t.post_ok('/orders', json={'amount': 0}).status_is(201).json_is('/paid', False)
    request = Pyjo.OpenTelemetry.OTLP.new().encode_metrics(t.app.metrics.collect())
    metrics = {m['name']: m for r in request['resourceMetrics'] for s in r['scopeMetrics'] for m in s['metrics']}
    is_deeply_ok([p['asInt'] for p in metrics['shop.orders']['sum']['dataPoints']], ['1', '1'], 'orders')
    is_ok(metrics['shop.payment.duration']['histogram']['dataPoints'][0]['count'], '2', 'payments')
    is_ok(metrics['shop.queue.size']['gauge']['dataPoints'][0]['asInt'], '1', 'queue')
    ok('http.server.request.duration' in metrics, 'requests')
    modes = [p['attributes'][0]['value']['stringValue'] for p in metrics['process.cpu.time']['sum']['dataPoints']]
    is_deeply_ok(modes, ['user', 'system'], 'CPU time')
    cmp_ok(metrics['process.uptime']['gauge']['dataPoints'][0]['asDouble'], '>', 0, 'uptime')
    is_ok(metrics['python.info']['gauge']['dataPoints'][0]['asInt'], '1', 'Python')

done_testing()
