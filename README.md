[![Home](https://img.shields.io/badge/%F0%9F%8F%A0-Pyjoyment-02a7a0)](https://pyjoyment.dev/)
[![GitHub](https://img.shields.io/github/stars/pyjoyment/Pyjo-OpenTelemetry?style=flat&label=GitHub%20%E2%AD%90&logo=github)](https://github.com/pyjoyment/Pyjo-OpenTelemetry)
[![Documentation](https://img.shields.io/badge/docs-Read_the_Docs-blue?logo=readthedocs&logoColor=white)](https://pyjoyment.readthedocs.io/projects/pyjo-opentelemetry/en/stable/)
[![License](https://img.shields.io/github/license/pyjoyment/Pyjo-OpenTelemetry.svg)](https://github.com/pyjoyment/Pyjo-OpenTelemetry/blob/main/LICENSE)
[![PyPI](https://img.shields.io/pypi/v/Pyjo-OpenTelemetry?logo=pypi&logoColor=white)](https://pypi.org/project/Pyjo-OpenTelemetry/)
[![Tests](https://github.com/pyjoyment/Pyjo-OpenTelemetry/actions/workflows/tests.yaml/badge.svg?branch=main)](https://github.com/pyjoyment/Pyjo-OpenTelemetry/actions/workflows/tests.yaml)
[![Trunk Check](https://github.com/pyjoyment/Pyjo-OpenTelemetry/actions/workflows/trunk-check.yaml/badge.svg?branch=main)](https://github.com/pyjoyment/Pyjo-OpenTelemetry/actions/workflows/trunk-check.yaml)

# Pyjo-OpenTelemetry

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/pyjoyment/Pyjoyment/main/Pyjoyment/resources/public/pyjo/logo-white-4x.png">
    <img src="https://raw.githubusercontent.com/pyjoyment/Pyjoyment/main/Pyjoyment/resources/public/pyjo/logo-black-4x.png" alt="Pyjoyment" width="322">
  </picture>
</p>

[OpenTelemetry](https://opentelemetry.io) for
[Pyjoyment](https://pyjoyment.dev/).

`Pyjoyment.Plugin.OpenTelemetry` sends the metrics of an application and of
Pyjoyment itself to a collector of OpenTelemetry, or to a backend that takes
OTLP: the durations of its requests by route, the requests in progress, the
requests of its user agent, the delay of the event loop, the connections and
the workers of its server, and, when the application adds them, those of the
process and of Python. `Pyjo.OpenTelemetry` sends them also without an application, with
OTLP over HTTP in JSON, without the SDK of OpenTelemetry.

## Installation

From [PyPI](https://pypi.org/project/Pyjo-OpenTelemetry/), with
[Pyjoyment](https://pypi.org/project/Pyjoyment/), which it depends on:

```sh
pip install Pyjo-OpenTelemetry
```

or, in a project managed with [uv](https://docs.astral.sh/uv/):

```sh
uv add Pyjo-OpenTelemetry
```

The development version is installed from the Git repository:

```sh
pip install git+https://github.com/pyjoyment/Pyjo-OpenTelemetry
```

## Usage

```python
# Pyjoyment.Lite
plugin('OpenTelemetry')

# Pyjoyment
app.plugin('OpenTelemetry')
```

The environment variables of OpenTelemetry name the service and the collector,
`http://localhost:4318` by default:

```sh
export OTEL_SERVICE_NAME=shop
export OTEL_EXPORTER_OTLP_ENDPOINT=http://collector:4318
python myapp.py prefork
```

Each worker of the server sends its metrics every 60 seconds, and once more
when it stops. The options of the plugin are `endpoint`, `headers`, `interval`,
`timeout`, `compression`, `ca`, `cert`, `key`, `metrics`, and, for a backend of
a cloud without a collector, `authorize`, which adds a token or a signature to
each request, and `max_data_points`, the most data points of a request.

On AWS Lambda, the plugin sends the metrics at the end of each invocation, which
waits for it, so a collector near the function and a short `timeout` keep it
short.

The metrics of the process and of Python, as the CPU time, the memory, the
garbage collector and the uptime, are added with one line:

```python
import Pyjo.Metrics.Runtime

Pyjo.Metrics.Runtime.new(app.metrics)
```

## Examples

`examples/shop.py` is an application of `Pyjoyment.Lite` with metrics of its
own:

```python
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
```

A collector that writes what it gets to its log shows them:

```sh
docker run --rm -p 4318:4318 otel/opentelemetry-collector
OTEL_SERVICE_NAME=shop OTEL_METRIC_EXPORT_INTERVAL=5000 python examples/shop.py daemon
```

## Documentation

The API of the modules, the options, the environment variables and the
examples are on
[Read the Docs](https://pyjoyment.readthedocs.io/projects/pyjo-opentelemetry/en/stable/).

## Status

An exporter of the metrics of Pyjoyment in a distribution of its own, as OTLP
and its conventions change on their own. It sends metrics, not traces nor logs.
