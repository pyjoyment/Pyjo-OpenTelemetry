"""
Pyjo.OpenTelemetry.MetricReader - Periodic export of metrics
============================================================
::

    from Pyjo.OpenTelemetry.MetricReader import MetricReader

    reader = MetricReader()

    # Or import the module, as in Google Python Style Guide

    import Pyjo.IOLoop
    import Pyjo.Metrics
    import Pyjo.OpenTelemetry.MetricReader

    reader = Pyjo.OpenTelemetry.MetricReader.new(interval=15)
    Pyjo.Metrics.singleton.add_reader(reader)

    # Export the metrics every 15 seconds while the event loop runs
    reader.start()
    Pyjo.IOLoop.start()

:mod:`Pyjo.OpenTelemetry.MetricReader` is a
:class:`~Pyjo.Metrics.Export.MetricReader` of :mod:`Pyjo.Metrics` that sends the
metrics of its process with :mod:`Pyjo.OpenTelemetry.OTLP`, as the
``PeriodicExportingMetricReader`` of the SDK of OpenTelemetry does.

Processes and threads
---------------------

Each process sends its own metrics, so the resource has an attribute
``service.instance.id`` of its own in each of them, a random UUID, by which the
backend tells the workers of :mod:`Pyjo.Server.Prefork` apart. One that the
resource has already, as of ``OTEL_RESOURCE_ATTRIBUTES``, stays as it is, so it
does not fit a server with more than one worker, whose series would be mixed
up.

The threads of :mod:`Pyjo.Server.Prethread` share the metrics, so one export
in an interval is for all of them, which any of them sends, and the last one
that stops sends the last one.

See also
--------

:mod:`Pyjo.OpenTelemetry`, :mod:`Pyjo.OpenTelemetry.OTLP`,
:mod:`Pyjo.Metrics.Export`, https://pyjoyment.dev.

Classes
-------
"""

import Pyjo.Collection
import Pyjo.IOLoop
import Pyjo.Metrics.Export
import Pyjo.Promise

from . import OTLP

import dataclasses
import os
import threading
import time
import uuid

from typing import Any, Self


INSTANCE = 'service.instance.id'


class Pyjo_OpenTelemetry_MetricReader(Pyjo.Metrics.Export.MetricReader):
    """
    :mod:`Pyjo.OpenTelemetry.MetricReader` inherits all methods from
    :class:`Pyjo.Metrics.Export.MetricReader` and implements the following new
    ones.
    """

    def __init__(self, *, exporter: OTLP.object | None = None, interval: float | None = None) -> None:
        """::

            reader = Pyjo.OpenTelemetry.MetricReader.new()
            reader = Pyjo.OpenTelemetry.MetricReader.new(
                exporter=Pyjo.OpenTelemetry.OTLP.new(endpoint='http://collector:4318'), interval=15
            )

        Construct a new :mod:`Pyjo.OpenTelemetry.MetricReader` object, which
        :meth:`Pyjo.Metrics.Pyjo_Metrics.add_reader` adds.
        """
        super().__init__()

        self.exporter: OTLP.object = exporter if exporter is not None else OTLP.new()
        """::

            exporter = reader.exporter
            reader.exporter = Pyjo.OpenTelemetry.OTLP.new(compression='gzip')

        The exporter that sends the metrics, defaults to a
        :mod:`Pyjo.OpenTelemetry.OTLP` object.
        """

        self.interval: float = (
            interval if interval is not None else OTLP.milliseconds(os.environ.get('OTEL_METRIC_EXPORT_INTERVAL'), 60)
        )
        """::

            seconds = reader.interval
            reader.interval = 15

        The time in seconds between two exports, defaults to the value of the
        environment variable ``OTEL_METRIC_EXPORT_INTERVAL``, which is in
        milliseconds, or ``60``.
        """
        if self.interval <= 0:
            raise ValueError(f'The interval of the export is not positive: {self.interval}')

        self._reset()

    # The state of the process, which a fork starts anew, with a lock of its own, as a thread of the parent may have held it
    def _reset(self) -> None:
        self._pid = os.getpid()
        self._instance: str | None = None
        self._lock = threading.Lock()
        self._due = 0.0
        self._exporting = False
        self._timers: dict[threading.Thread, str] = {}

    def _process(self) -> None:
        if self._pid != os.getpid():
            self._reset()

    def collect(self) -> Pyjo.Metrics.Export.MetricsData:
        """::

            data = reader.collect()

        Collect the metrics of the process, with the attribute
        ``service.instance.id`` of its resource.
        """
        self._process()
        data = super().collect()

        # Not before the first metrics, as each environment of AWS Lambda that SnapStart restores has the state of one
        # initialization
        with self._lock:
            if self._instance is None:
                self._instance = str(uuid.uuid4())
            id = self._instance

        def instance(metrics: Pyjo.Metrics.Export.ResourceMetrics) -> Pyjo.Metrics.Export.ResourceMetrics:
            attributes = {INSTANCE: id, **metrics.resource.attributes}
            return dataclasses.replace(metrics, resource=dataclasses.replace(metrics.resource, attributes=attributes))

        return Pyjo.Metrics.Export.MetricsData(
            resource_metrics=Pyjo.Collection.object(instance(metrics) for metrics in data.resource_metrics)
        )

    def export_p(self, retry: bool = True, timeout: float | None = None) -> Pyjo.Promise.object:
        """::

            promise = reader.export_p()
            promise = reader.export_p(retry=False)

        Collect the metrics and send them, and return a promise of
        :meth:`Pyjo.OpenTelemetry.OTLP.Pyjo_OpenTelemetry_OTLP.export_metrics_p`.
        """
        return self.exporter.export_metrics_p(self.collect(), retry=retry, timeout=timeout)

    def flush(self, timeout: float | None = None) -> None:
        """::

            reader.flush()
            reader.flush(timeout=1)

        Export the metrics and wait for it, for a program whose event loop does
        not run all the time, as an event function of AWS Lambda. It has no
        retry, and an export that fails is a warning in the log of the
        :attr:`exporter`, as :meth:`start` has it. The timeout in seconds only
        shortens the one of the :attr:`exporter`. In an event loop that runs
        already, the export goes on without waiting for it.
        """
        self._export_p(retry=False, timeout=timeout).wait()

    def start(self) -> Self:
        """::

            reader = reader.start()

        Export the metrics every :attr:`interval` with a timer of the event
        loop of the thread, :data:`Pyjo.IOLoop.singleton`, which it keeps
        running until :meth:`stop_p`. An export that fails is a warning in the
        log of the :attr:`exporter`, and the next one has its values, as the
        metrics are cumulative.
        """
        self._process()
        thread = threading.current_thread()
        with self._lock:
            if thread in self._timers:
                return self
            if not self._alive():
                self._due = time.monotonic() + self.interval * 0.9
            self._timers[thread] = Pyjo.IOLoop.recurring(self.interval, lambda loop: self._tick())
        return self

    def stop_p(self) -> Pyjo.Promise.object:
        """::

            promise = reader.stop_p()

        Stop the timer of the thread, and return a promise that is fulfilled
        once the last metrics are sent, when no other thread exports them, or
        have failed to be, as :meth:`start` has it, without a retry, so that
        a collector that is down does not hold the end of the program.
        """
        self._process()
        with self._lock:
            id = self._timers.pop(threading.current_thread(), None)
            last = not self._alive()
        if id is not None:
            Pyjo.IOLoop.remove(id)
        if id is None or not last or self.metrics is None:
            return Pyjo.Promise.resolve()
        return self._export_p(retry=False)

    # The threads that have not ended without stop_p, as at an immediate stop of a server
    def _alive(self) -> bool:
        self._timers = {thread: id for thread, id in self._timers.items() if thread.is_alive()}
        return bool(self._timers)

    # The timers of the threads come at any time of an interval, and the first one after its end exports, with a tolerance,
    # as a timer that comes a moment earlier than the last time would wait for the next one
    def _tick(self) -> None:
        if self.metrics is None:
            return
        with self._lock:
            if self._exporting or (now := time.monotonic()) < self._due:
                return
            self._due = now + self.interval * 0.9
            self._exporting = True
        self._export_p().lastly(self._exported)

    def _exported(self, *args: Any) -> None:
        self._exporting = False

    def _export_p(self, retry: bool = True, timeout: float | None = None) -> Pyjo.Promise.object:
        def failed(reason: Any = None) -> None:
            # An export that is cancelled, as the event loop ends, has a reason without a text
            self.exporter.log.warn(str(reason) or f'OTLP export failed: {type(reason).__name__}')

        # A callback of an observable instrument that fails is a warning of the metrics already
        return self.export_p(retry=retry, timeout=timeout).then(lambda *args: None, failed)


new = Pyjo_OpenTelemetry_MetricReader.new
object = Pyjo_OpenTelemetry_MetricReader
MetricReader = Pyjo_OpenTelemetry_MetricReader
