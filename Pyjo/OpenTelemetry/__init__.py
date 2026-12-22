"""
Pyjo.OpenTelemetry - OpenTelemetry for Pyjoyment
================================================
::

    import Pyjo.Metrics
    import Pyjo.OpenTelemetry.MetricReader

    metrics = Pyjo.Metrics.new(resource={'service.name': 'shop'})
    reader = Pyjo.OpenTelemetry.MetricReader.new()
    metrics.add_reader(reader)

    orders = metrics.meter('shop').create_counter('shop.orders', unit='{order}')
    orders.add(1, {'status': 'paid'})

    # At the end of a script
    reader.export_p().wait()

:mod:`Pyjo.OpenTelemetry` sends the metrics of :mod:`Pyjo.Metrics`, of an
application and of Pyjoyment itself, to a collector of `OpenTelemetry
<https://opentelemetry.io>`_, or to a backend that takes OTLP, without the SDK
of OpenTelemetry. In an application of :mod:`Pyjoyment`,
:mod:`Pyjoyment.Plugin.OpenTelemetry` sends them periodically from each worker
of its server.

:mod:`Pyjo.OpenTelemetry.MetricReader`
    The reader of the metrics of the process, which exports them with a timer.

:mod:`Pyjo.OpenTelemetry.OTLP`
    The exporter of OTLP over HTTP, with its environment variables.

Environment variables
---------------------

The variables of the specification of OpenTelemetry configure both of them,
and the ones with ``METRICS`` come before the ones without it.

``OTEL_EXPORTER_OTLP_ENDPOINT``
    The base URL of the collector, defaults to ``http://localhost:4318``, to
    which ``v1/metrics`` is added.

``OTEL_EXPORTER_OTLP_METRICS_ENDPOINT``
    The URL for the metrics, as it is.

``OTEL_EXPORTER_OTLP_HEADERS``, ``OTEL_EXPORTER_OTLP_METRICS_HEADERS``
    The headers of the requests, as ``api-key=secret,tenant=shop``, whose
    values are decoded as of a URL.

``OTEL_EXPORTER_OTLP_COMPRESSION``, ``OTEL_EXPORTER_OTLP_METRICS_COMPRESSION``
    ``gzip`` or ``none``, the default.

``OTEL_EXPORTER_OTLP_TIMEOUT``, ``OTEL_EXPORTER_OTLP_METRICS_TIMEOUT``
    The time of an export with its retries, in milliseconds, defaults to
    ``10000``.

``OTEL_EXPORTER_OTLP_CERTIFICATE``, ``OTEL_EXPORTER_OTLP_METRICS_CERTIFICATE``
    The file of the certificate authority that verifies the collector.

``OTEL_EXPORTER_OTLP_CLIENT_CERTIFICATE``, ``OTEL_EXPORTER_OTLP_METRICS_CLIENT_CERTIFICATE``
    The file of the certificate of the client.

``OTEL_EXPORTER_OTLP_CLIENT_KEY``, ``OTEL_EXPORTER_OTLP_METRICS_CLIENT_KEY``
    The file of the key of the client.

``OTEL_EXPORTER_OTLP_PROTOCOL``, ``OTEL_EXPORTER_OTLP_METRICS_PROTOCOL``
    Only ``http/json``, the default here, is there; another one is warned of.

``OTEL_METRIC_EXPORT_INTERVAL``
    The time between two exports, in milliseconds, defaults to ``60000``.

``OTEL_METRICS_EXPORTER``, ``OTEL_SDK_DISABLED``
    ``none`` and ``true`` turn :mod:`Pyjoyment.Plugin.OpenTelemetry` off.

``OTEL_SERVICE_NAME``, ``OTEL_RESOURCE_ATTRIBUTES``
    The resource, of :attr:`Pyjo.Metrics.Pyjo_Metrics.resource`.

See also
--------

:mod:`Pyjoyment.Plugin.OpenTelemetry`, :mod:`Pyjo.Metrics`,
https://pyjoyment.dev, https://opentelemetry.io.
"""

import importlib.metadata


__version__ = importlib.metadata.version('Pyjo-OpenTelemetry')
"""The version of the distribution, of its metadata, which the workflow Automated version sets in pyproject.toml."""
