import Pyjo.Metrics
import Pyjo.Metrics.Runtime

from Pyjoyment.Lite import *


# The metrics of the application and of Pyjoyment, sent to the collector of OTEL_EXPORTER_OTLP_ENDPOINT
plugin('OpenTelemetry')

# The metrics of the process and of Python, as its CPU time, its memory and its garbage collector
Pyjo.Metrics.Runtime.new(app.metrics)

# The instruments of the application, created once
meter = app.metrics.meter('shop')
orders = meter.create_counter('shop.orders', unit='{order}', description='Orders.')
payment = meter.create_histogram(
    'shop.payment.duration',
    unit='s',
    description='Duration of the payment of an order.',
    explicit_bucket_boundaries_advisory=[0.1, 0.5, 1, 5],
)
queue = []
meter.create_observable_gauge(
    'shop.queue.size',
    callbacks=[lambda options: [Pyjo.Metrics.Observation(len(queue))]],
    unit='{order}',
    description='Orders to send.',
)


def pay(order):
    # The payment of an order, as a request to a payment gateway
    return order.get('amount', 0) > 0


@post('/orders')
def order(c):
    data = c.req.json() or {}
    with payment.time():
        paid = pay(data)
    orders.add(1, {'status': 'paid' if paid else 'declined'})
    if paid:
        queue.append(data)
    c.render(json={'paid': paid}, status=201)


app.start()
