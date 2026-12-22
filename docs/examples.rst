Examples
========

An application with metrics of its own
--------------------------------------

``examples/shop.py`` is an application of :mod:`Pyjoyment.Lite` with a counter
of its orders, a histogram of the durations of their payments and a gauge of
its queue, next to the metrics of Pyjoyment. ::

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
