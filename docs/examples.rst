Examples
========

An application with metrics of its own
--------------------------------------

``examples/shop.py`` is an application of :mod:`Pyjoyment.Lite` with a counter
of its orders, a histogram of the durations of their payments and a gauge of
its queue, next to the metrics of Pyjoyment, of the process and of Python. ::

    OTEL_SERVICE_NAME=shop OTEL_EXPORTER_OTLP_ENDPOINT=http://collector:4318 python examples/shop.py prefork

.. include:: ../examples/shop.py
   :code: python


Collector
---------

A collector of OpenTelemetry that writes the metrics that it gets to its log:

.. code-block:: yaml

    receivers:
      otlp:
        protocols:
          http:
            endpoint: 0.0.0.0:4318
    exporters:
      debug:
        verbosity: detailed
    service:
      pipelines:
        metrics:
          receivers: [otlp]
          exporters: [debug]


Prometheus
----------

Prometheus takes OTLP itself with ``--web.enable-otlp-receiver``, without a
collector, as the job of ``service.name`` and the instance of
``service.instance.id``: ::

    export OTEL_SERVICE_NAME=shop
    export OTEL_EXPORTER_OTLP_ENDPOINT=http://prometheus:9090/api/v1/otlp

Prometheus has no ``up`` of a server that sends its metrics, so an alert for one
that is down looks for a metric that does not come anymore, as the uptime of
:mod:`Pyjo.Metrics.Runtime`, for longer than the interval of the exports:

.. code-block:: yaml

    - alert: ShopDown
      expr: absent_over_time(process_uptime_seconds{job="shop"}[3m])

A server that is started again has another ``service.instance.id``, so its
metrics are series of their own, and its uptime starts from zero in a new one.
