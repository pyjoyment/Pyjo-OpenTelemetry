"""
Pyjoyment.Plugin.OpenTelemetry - OpenTelemetry plugin
=====================================================
::

    # Pyjoyment
    app.plugin('OpenTelemetry')
    app.plugin('OpenTelemetry', endpoint='http://collector:4318')

    # Pyjoyment.Lite
    plugin('OpenTelemetry')
    plugin('OpenTelemetry', interval=15)

:mod:`Pyjoyment.Plugin.OpenTelemetry` sends the metrics of the application and
of Pyjoyment, ``app.metrics`` of :mod:`Pyjo.Metrics`, to a collector of
`OpenTelemetry <https://opentelemetry.io>`_, or to a backend that takes OTLP,
periodically while its server runs, and once more when it stops gracefully. ::

    $ export OTEL_SERVICE_NAME=shop
    $ export OTEL_EXPORTER_OTLP_ENDPOINT=http://collector:4318
    $ python myapp.py prefork

The options of the plugin come before the environment variables of
OpenTelemetry, which :mod:`Pyjo.OpenTelemetry` lists.

The metrics record from the moment that the plugin is loaded, and cost nothing
without it. The instruments of the application are those of
:meth:`Pyjo.Metrics.Pyjo_Metrics.meter`. ::

    orders = app.metrics.meter('shop').create_counter('shop.orders', unit='{order}')
    orders.add(1, {'status': 'paid'})

The metrics of the process and of Python, as ``process.cpu.time`` and
``cpython.gc.collections`` of the semantic conventions, are those of
:mod:`Pyjo.Metrics.Runtime`, which the application adds. ::

    Pyjo.Metrics.Runtime.new(app.metrics)

Each worker of :mod:`Pyjo.Server.Prefork` sends its own metrics, with a
``service.instance.id`` of its own, as :mod:`Pyjo.OpenTelemetry.MetricReader`
has it, and the threads of :mod:`Pyjo.Server.Prethread` send theirs together.
In an ASGI server, the export runs from its lifespan. A server that runs no
event loop between the requests, as WSGI or CGI, has no timer that would send
them.

AWS Lambda
----------

Lambda freezes an event function between its invocations, so the plugin sends
the metrics at the end of each invocation of :mod:`Pyjo.Server.Lambda` instead
of periodically, once, without a retry, as the next export has the values of one
that failed. The invocation waits for it, and so does the client, unless the
response is a stream, so a collector near the function, as one of a Lambda
extension on ``http://localhost:4318``, and a short ``timeout`` keep it short.
The export leaves the last half a second of the time of the invocation to the
response. ::

    # Pyjoyment.Lite
    plugin('OpenTelemetry', timeout=1)

    handler = app.start()

Each environment of the function is an instance of the service, with a
``service.instance.id`` of its own.

Options
-------

:mod:`Pyjoyment.Plugin.OpenTelemetry` supports the following options.

authorize
~~~~~~~~~
::

    # Pyjoyment.Lite
    async def authorize(tx):
        tx.req.headers.authorization = f'Bearer {await token_p()}'

    plugin('OpenTelemetry', endpoint='https://otlp.example.com', authorize=authorize)

A callable that gets the :mod:`Pyjo.Transaction.HTTP` of each request before it
is sent and changes it, as with a token that expires or the signature of the
request, for a backend that takes the metrics without a collector. It may
return a promise or be a coroutine function.

ca, cert, key
~~~~~~~~~~~~~
::

    # Pyjoyment.Lite
    plugin('OpenTelemetry', ca='/etc/tls/ca.crt', cert='/etc/tls/client.crt', key='/etc/tls/client.key')

The files of the certificate authority that verifies the collector, and of the
certificate and the key of the client.

compression
~~~~~~~~~~~
::

    # Pyjoyment.Lite
    plugin('OpenTelemetry', compression='gzip')

The compression of the requests, defaults to ``none``.

endpoint
~~~~~~~~
::

    # Pyjoyment.Lite
    plugin('OpenTelemetry', endpoint='https://otlp.example.com')

The base URL of the collector, to which ``v1/metrics`` is added, defaults to
``http://localhost:4318``.

headers
~~~~~~~
::

    # Pyjoyment.Lite
    plugin('OpenTelemetry', headers={'api-key': 'secret'})

The headers of the requests.

interval
~~~~~~~~
::

    # Pyjoyment.Lite
    plugin('OpenTelemetry', interval=15)

The time in seconds between two exports, defaults to ``60``. On AWS Lambda, each
invocation has an export instead.

max_data_points
~~~~~~~~~~~~~~~
::

    # Pyjoyment.Lite
    plugin('OpenTelemetry', max_data_points=200)

The most data points of a request, as a backend may limit them, without a limit
by default. An export with more of them is sent in several requests.

metrics
~~~~~~~
::

    # Pyjoyment.Lite
    plugin('OpenTelemetry', metrics=Pyjo.Metrics.new())

The :mod:`Pyjo.Metrics` to send, defaults to ``app.metrics``.

timeout
~~~~~~~
::

    # Pyjoyment.Lite
    plugin('OpenTelemetry', timeout=5)

The time in seconds of an export with all its requests and their retries,
defaults to ``10``. The last export comes after the graceful stop of the server,
without a retry, so both have to fit in the time that a platform gives the
server after ``TERM``, as the 10 seconds of Google Cloud Run. ::

    $ python myapp.py prefork --graceful-timeout 4

See also
--------

:mod:`Pyjo.OpenTelemetry`, :mod:`Pyjo.Metrics`, :mod:`Pyjo.Metrics.Runtime`,
:mod:`Pyjo.Server.Lambda`, https://pyjoyment.dev.

Classes
-------
"""

import Pyjo.IOLoop
import Pyjo.Metrics.Export
import Pyjo.Promise
import Pyjoyment.Plugin

import importlib
import os

from typing import TYPE_CHECKING, Any


if TYPE_CHECKING:
    import Pyjoyment


# Pyright takes the regular package Pyjo of Pyjoyment, which hides the modules of the checkout
_reader: Any = importlib.import_module('Pyjo.OpenTelemetry.MetricReader')
_otlp: Any = importlib.import_module('Pyjo.OpenTelemetry.OTLP')


# The seconds of an invocation of AWS Lambda that an export leaves to its response
RESERVE = 0.5


class Pyjoyment_Plugin_OpenTelemetry(Pyjoyment.Plugin.object):
    """
    :mod:`Pyjoyment.Plugin.OpenTelemetry` inherits all methods from
    :mod:`Pyjoyment.Plugin` and implements the following new ones.
    """

    def register(
        self, app: 'Pyjoyment.object', conf: dict[str, Any] | None = None
    ) -> Pyjo.Metrics.Export.MetricReader | None:
        """::

            reader = plugin.register(Pyjoyment.new())
            reader = plugin.register(Pyjoyment.new(), {'interval': 15})

        Register the hooks of the export in :mod:`Pyjoyment` application and
        return its :mod:`Pyjo.OpenTelemetry.MetricReader`, or ``None`` when
        ``OTEL_SDK_DISABLED`` or ``OTEL_METRICS_EXPORTER`` turns it off.
        """
        if _disabled():
            return None
        conf = conf or {}
        options = (
            'authorize',
            'ca',
            'cert',
            'compression',
            'endpoint',
            'headers',
            'key',
            'max_data_points',
            'timeout',
        )
        exporter = _otlp.new(log=app.log, **{k: conf[k] for k in options if k in conf})
        reader = _reader.new(exporter=exporter, interval=conf.get('interval'))
        metrics: Any = given if (given := conf.get('metrics')) is not None else app.metrics
        metrics.add_reader(reader)
        pid = os.getpid()

        # The lifespan of an ASGI server, whose event loop runs already, and which has no start of the server of its own
        def before_server_start(server: Any, app: Any) -> None:
            if Pyjo.IOLoop.is_running():
                reader.start()

        def after_server_start(server: Any, app: 'Pyjoyment.object') -> None:
            if os.getpid() != pid and 'service.instance.id' in metrics.resource:
                app.log.warn('The workers have the same service.instance.id, which mixes their metrics up')
            reader.start()

        def after_server_stop(server: Any, app: Any) -> Pyjo.Promise.object:
            return reader.stop_p()

        # The end of an invocation of AWS Lambda, after the server has recorded the duration of the request in its own
        # subscriber, and before Lambda freezes the process, where no timer runs and after_server_stop never comes
        def finish(tx: Any) -> None:
            context = tx.req.env.get('lambda.context')
            left = context.get_remaining_time_in_millis() / 1000 - RESERVE if context is not None else None
            if left is None or left > 0:
                reader.flush(timeout=left)

        def before_dispatch(c: Any) -> None:
            if 'lambda.event' in c.req.env:
                c.tx.on('finish', finish)

        app.hook('before_dispatch', before_dispatch)
        app.hook('before_server_start', before_server_start)
        app.hook('after_server_start', after_server_start)
        app.hook('after_server_stop', after_server_stop)
        return reader


def _disabled() -> bool:
    if os.environ.get('OTEL_SDK_DISABLED', '').strip().lower() == 'true':
        return True
    exporters = os.environ.get('OTEL_METRICS_EXPORTER') or 'otlp'
    return 'otlp' not in [name.strip() for name in exporters.split(',')]


new = Pyjoyment_Plugin_OpenTelemetry.new
object = Pyjoyment_Plugin_OpenTelemetry
OpenTelemetry = Pyjoyment_Plugin_OpenTelemetry
