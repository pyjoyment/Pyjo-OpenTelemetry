"""
Pyjo.OpenTelemetry.OTLP - Exporter of OTLP over HTTP
====================================================
::

    from Pyjo.OpenTelemetry.OTLP import OTLP

    otlp = OTLP(endpoint='http://collector:4318')

    # Or import the module, as in Google Python Style Guide

    import Pyjo.OpenTelemetry.OTLP

    otlp = Pyjo.OpenTelemetry.OTLP.new(endpoint='http://collector:4318', compression='gzip')

    # Send the metrics that a reader of Pyjo.Metrics has collected
    otlp.export_metrics_p(reader.collect()).wait()

:mod:`Pyjo.OpenTelemetry.OTLP` sends the metrics of :mod:`Pyjo.Metrics.Export`
with the `protocol of OpenTelemetry <https://opentelemetry.io/docs/specs/otlp/>`_,
OTLP over HTTP with its encoding of JSON, ``http/json``, which the collector
takes on the port of ``http/protobuf``, 4318, with :mod:`Pyjo.UserAgent`.

An export that fails with the status ``429``, ``502``, ``503`` or ``504``, or
without a response, is sent again, after the time of ``Retry-After`` or an
exponential backoff with jitter, until :attr:`~Pyjo_OpenTelemetry_OTLP.timeout`
is over. The requests of the exporter are not in the metrics themselves.

Backends of clouds
------------------

A backend may take the metrics without a collector, and authorize each request
with a token that expires or with its signature, and limit its data points.
:attr:`~Pyjo_OpenTelemetry_OTLP.authorize` changes the request before it is
sent, and :attr:`~Pyjo_OpenTelemetry_OTLP.max_data_points` splits an export into
several requests. ::

    async def authorize(tx):
        tx.req.headers.authorization = f'Bearer {await token_p()}'

    otlp = Pyjo.OpenTelemetry.OTLP.new(
        endpoint='https://otlp.example.com', authorize=authorize, max_data_points=200
    )

See also
--------

:mod:`Pyjo.OpenTelemetry`, :mod:`Pyjo.OpenTelemetry.MetricReader`,
https://pyjoyment.dev.

Classes
-------
"""

import Pyjo.Base
import Pyjo.Collection
import Pyjo.IOLoop
import Pyjo.Log
import Pyjo.Metrics
import Pyjo.Metrics.Export
import Pyjo.Promise
import Pyjo.Transaction.HTTP
import Pyjo.URL
import Pyjo.UserAgent

from . import __version__

import dataclasses
import gzip
import itertools
import json
import math
import os
import random
import time
import urllib.parse

from collections.abc import Awaitable, Callable, Iterator, Mapping
from typing import Any, cast


ENDPOINT = 'http://localhost:4318'
"""The default base URL of the collector."""

PROTOCOL = 'http/json'
"""The protocol of OTLP that the exporter has."""

# The sizes of a request and of a response that the specification recommends
MAX_REQUEST_SIZE = 64 * 1024 * 1024
MAX_RESPONSE_SIZE = 4 * 1024 * 1024

# The statuses that a client sends the same request again for
_RETRYABLE = frozenset((429, 502, 503, 504))

_INT64 = range(-(2**63), 2**63)

type Authorize = Callable[[Pyjo.Transaction.HTTP.object], Any]
type _Entry = tuple[Pyjo.Metrics.Export.ResourceMetrics, Pyjo.Metrics.Export.ScopeMetrics, Pyjo.Metrics.Export.Metric]


class Pyjo_OpenTelemetry_OTLP(Pyjo.Base.object):
    """
    :mod:`Pyjo.OpenTelemetry.OTLP` inherits all methods from :mod:`Pyjo.Base`
    and implements the following new ones.
    """

    def __init__(
        self,
        *,
        authorize: Authorize | None = None,
        ca: str | None = None,
        cert: str | None = None,
        compression: str | None = None,
        endpoint: str | None = None,
        headers: Mapping[str, str] | None = None,
        key: str | None = None,
        log: Pyjo.Log.object | None = None,
        max_data_points: int | None = None,
        timeout: float | None = None,
    ) -> None:
        """::

            otlp = Pyjo.OpenTelemetry.OTLP.new()
            otlp = Pyjo.OpenTelemetry.OTLP.new(endpoint='https://otlp.example.com', headers={'api-key': 'secret'})

        Construct a new :mod:`Pyjo.OpenTelemetry.OTLP` object, whose attributes
        default to the environment variables of :mod:`Pyjo.OpenTelemetry`.
        """
        self.log: Pyjo.Log.object = log if log is not None else Pyjo.Log.new()
        """::

            log = otlp.log
            otlp.log = app.log

        The log of the warnings, defaults to a :mod:`Pyjo.Log` object.
        """

        self.authorize = authorize
        """::

            authorize = otlp.authorize
            otlp.authorize = lambda tx: tx.req.headers.header('Authorization', f'Bearer {token()}')

        A callable that gets the :mod:`Pyjo.Transaction.HTTP` of each request
        before it is sent, with its headers and its body as they are sent,
        compressed too, and changes it in place, as with the signature of the
        request. It may return a promise or be a coroutine function, which the
        request waits for within :attr:`timeout`. A request that is sent again
        is a new one, which it gets too, and one that it fails for is not sent.
        """

        self.ca = ca or _env('CERTIFICATE')
        """::

            ca = otlp.ca
            otlp.ca = '/etc/tls/ca.crt'

        The file of the certificate authority that verifies the collector.
        """

        self.cert = cert or _env('CLIENT_CERTIFICATE')
        """::

            cert = otlp.cert
            otlp.cert = '/etc/tls/client.crt'

        The file of the certificate of the client.
        """

        self.compression = compression or _env('COMPRESSION') or 'none'
        """::

            compression = otlp.compression
            otlp.compression = 'gzip'

        The compression of the requests, ``gzip`` or ``none``, the default.
        """
        if self.compression not in ('gzip', 'none'):
            raise ValueError(f'Unknown compression of OTLP: {self.compression!r}')

        if endpoint is not None:
            url = _signal(endpoint)
        elif own := os.environ.get('OTEL_EXPORTER_OTLP_METRICS_ENDPOINT'):
            url = Pyjo.URL.new(own)
        else:
            url = _signal(os.environ.get('OTEL_EXPORTER_OTLP_ENDPOINT') or ENDPOINT)
        if url.scheme not in ('http', 'https') or not url.host:
            raise ValueError(f'The endpoint of OTLP is no URL of HTTP: {str(url)!r}')

        self.url: Pyjo.URL.object = url
        """::

            url = otlp.url
            otlp.url = Pyjo.URL.new('http://collector:4318/v1/metrics')

        The URL that the metrics are sent to, of ``endpoint``, the base URL of
        the collector, with ``v1/metrics`` added.
        """

        self.headers: dict[str, str] = dict(headers) if headers is not None else _headers(_env('HEADERS') or '')
        """::

            headers = otlp.headers
            otlp.headers = {'api-key': 'secret'}

        The headers of the requests, as the ones that authorize them.
        """

        self.key = key or _env('CLIENT_KEY')
        """::

            key = otlp.key
            otlp.key = '/etc/tls/client.key'

        The file of the key of the client.
        """

        self.max_data_points = max_data_points
        """::

            max_data_points = otlp.max_data_points
            otlp.max_data_points = 200

        The most data points of a request, each the value of a metric with its
        attributes, without a limit by default. An export with more of them is
        sent in several requests, one after another on the same connection, and
        a metric with more of them is split too.
        """
        if max_data_points is not None and max_data_points < 1:
            raise ValueError(f'The most data points of a request of OTLP is not positive: {max_data_points}')

        self.timeout: float = timeout if timeout is not None else milliseconds(_env('TIMEOUT'), 10)
        """::

            seconds = otlp.timeout
            otlp.timeout = 5

        The time in seconds of an export with all its requests and their
        retries, defaults to ``10``.
        """

        if (protocol := _env('PROTOCOL')) and protocol != PROTOCOL:
            self.log.warn(f'OTLP is sent with the protocol {PROTOCOL}, not {protocol} of the environment')

    def encode_metrics(self, data: Pyjo.Metrics.Export.MetricsData) -> dict[str, Any]:
        """::

            request = otlp.encode_metrics(reader.collect())

        The message ``ExportMetricsServiceRequest`` of the metrics, as the
        values of its JSON.
        """
        return {
            'resourceMetrics': [
                {
                    'resource': {'attributes': _attributes(resource_metrics.resource.attributes)},
                    'scopeMetrics': [_scope(scope_metrics) for scope_metrics in resource_metrics.scope_metrics],
                    **_schema(resource_metrics.schema_url),
                }
                for resource_metrics in data.resource_metrics
                if resource_metrics.scope_metrics
            ]
        }

    def export_metrics_p(
        self, data: Pyjo.Metrics.Export.MetricsData, retry: bool = True, timeout: float | None = None
    ) -> Pyjo.Promise.object:
        """::

            promise = otlp.export_metrics_p(reader.collect())
            promise = otlp.export_metrics_p(reader.collect(), retry=False)
            promise = otlp.export_metrics_p(reader.collect(), timeout=1)

        Send the metrics, and return a promise that is fulfilled once the
        collector has taken them, or rejected when it has not within
        :attr:`timeout`, or the one given if it is shorter. Metrics that the
        collector rejects a part of are a warning in :attr:`log`, and nothing
        is sent without metrics. One of several requests that fails does not
        stop the ones after it, and the promise is rejected with the errors of
        all of them.
        """
        if self.max_data_points is not None:
            batches = list(_batches(data, self.max_data_points))
        else:
            batches = [data] if any(metrics.scope_metrics for metrics in data.resource_metrics) else []
        return Pyjo.Promise.new(self._send(self.url, batches, retry, timeout)) if batches else Pyjo.Promise.resolve()

    async def _send(
        self, url: Pyjo.URL.object, batches: list[Pyjo.Metrics.Export.MetricsData], retry: bool, timeout: float | None
    ) -> None:
        deadline = time.monotonic() + (self.timeout if timeout is None else min(timeout, self.timeout))
        errors: list[str] = []

        # A user agent of its own for the export, whose connection does not wait for the next one, with metrics that nobody
        # reads, as its requests would be a part of the next export
        with Pyjo.UserAgent.new(
            ca=self.ca,
            cert=self.cert,
            key=self.key,
            max_redirects=0,
            max_response_size=MAX_RESPONSE_SIZE,
            metrics=Pyjo.Metrics.new(),
        ) as ua:
            ua.transactor.name = f'OTel-OTLP-Exporter-Pyjoyment/{__version__}'
            for batch in batches:
                if (error := await self._send_batch(ua, url, batch, deadline, retry)) is not None:
                    errors.append(error)

        if errors:
            part = f' for {len(errors)} of {len(batches)} requests' if len(batches) > 1 else ''
            raise RuntimeError(f'OTLP export to {url.host_port} failed{part}: {"; ".join(dict.fromkeys(errors))}')

    # Send a request until the collector takes it, or return the error
    async def _send_batch(
        self,
        ua: Pyjo.UserAgent.object,
        url: Pyjo.URL.object,
        batch: Pyjo.Metrics.Export.MetricsData,
        deadline: float,
        retry: bool,
    ) -> str | None:
        body = json.dumps(self.encode_metrics(batch), ensure_ascii=False, separators=(',', ':'))
        content = body.encode('utf-8', 'replace')
        if len(content) > MAX_REQUEST_SIZE:
            return f'the request of {len(content)} bytes is larger than {MAX_REQUEST_SIZE}'
        headers = {'Content-Type': 'application/json', **self.headers}
        if self.compression == 'gzip':
            content = gzip.compress(content, mtime=0)
            headers['Content-Encoding'] = 'gzip'

        for attempt in itertools.count():
            # The signature of a request has its time, so each attempt is a request of its own
            tx = ua.build_tx('POST', url, headers, content)
            try:
                await self._authorize(tx, deadline)
            except Exception as e:
                return f'the request is not authorized: {str(e).rstrip()}'

            if (left := deadline - time.monotonic()) <= 0:
                return 'no time left'
            ua.connect_timeout = ua.inactivity_timeout = ua.request_timeout = left
            after: float | None = None
            try:
                tx = await ua.start_p(tx)
            except Exception as e:
                error, retryable = str(e).rstrip(), True
            else:
                if tx.res.is_success:
                    self._accepted(tx.res.json())
                    return None
                error, retryable = _error(tx.res), tx.res.code in _RETRYABLE
                after = _retry_after(tx.res.headers.header('Retry-After'))

            wait: float = after if after is not None else math.ldexp(random.uniform(0.5, 1), attempt)
            if not retry or not retryable or time.monotonic() + wait >= deadline:
                return error
            await Pyjo.Promise.timer(wait)
        return None

    # The timer is removed, as one of Pyjo.Promise.timeout would keep the event loop running after the export
    async def _authorize(self, tx: Pyjo.Transaction.HTTP.object, deadline: float) -> None:
        result = self.authorize(tx) if self.authorize is not None else None
        if not isinstance(result, Awaitable):
            return
        own = not isinstance(result, Pyjo.Promise.object)
        promise = Pyjo.Promise.new(cast(Awaitable[Any], result)) if own else result
        late = Pyjo.Promise.new()
        left = max(0, deadline - time.monotonic())
        id = Pyjo.IOLoop.timer(left, lambda loop: late.reject('no time left'))
        try:
            await Pyjo.Promise.race(promise, late)
        finally:
            Pyjo.IOLoop.remove(id)
            # A coroutine is of this request, while others may wait for a promise, as of a token
            if own:
                promise.cancel()

    # The collector has taken the request, but may have rejected a part of it, which is not sent again
    def _accepted(self, response: Any) -> None:
        partial = _object(_object(response).get('partialSuccess'))
        rejected, message = partial.get('rejectedDataPoints') or 0, partial.get('errorMessage') or ''
        if str(rejected) != '0' or message:
            self.log.warn(f'OTLP export: {rejected} data points rejected: {str(message)[:500]}')


# The metrics in parts that have a number of data points at most, in the order of the metrics
def _batches(data: Pyjo.Metrics.Export.MetricsData, limit: int) -> Iterator[Pyjo.Metrics.Export.MetricsData]:
    batch: list[_Entry] = []
    room = limit
    for resource_metrics in data.resource_metrics:
        for scope_metrics in resource_metrics.scope_metrics:
            for metric in scope_metrics.metrics:
                points = metric.data.data_points
                start = 0
                while start < len(points):
                    part: Any = Pyjo.Collection.object(points[start : start + room])
                    part_metric = dataclasses.replace(metric, data=dataclasses.replace(metric.data, data_points=part))
                    batch.append((resource_metrics, scope_metrics, part_metric))
                    start += len(part)
                    room -= len(part)
                    if not room:
                        yield _joined(batch)
                        batch, room = [], limit
    if batch:
        yield _joined(batch)


# The metrics of a part under their resources and scopes again
def _joined(batch: list[_Entry]) -> Pyjo.Metrics.Export.MetricsData:
    return Pyjo.Metrics.Export.MetricsData(
        resource_metrics=Pyjo.Collection.object(
            dataclasses.replace(
                resource[0][0],
                scope_metrics=Pyjo.Collection.object(
                    dataclasses.replace(scope[0][1], metrics=Pyjo.Collection.object(entry[2] for entry in scope))
                    for scope in _grouped(resource, 1)
                ),
            )
            for resource in _grouped(batch, 0)
        )
    )


def _grouped(entries: list[_Entry], index: int) -> Iterator[list[_Entry]]:
    return (list(group) for _, group in itertools.groupby(entries, key=lambda entry: id(entry[index])))


# A variable of the metrics, or the one of every signal
def _env(name: str) -> str | None:
    env = os.environ
    return env.get(f'OTEL_EXPORTER_OTLP_METRICS_{name}') or env.get(f'OTEL_EXPORTER_OTLP_{name}') or None


def _signal(endpoint: str) -> Pyjo.URL.object:
    url = Pyjo.URL.new(endpoint)
    url.path = f'{str(url.path).rstrip("/")}/v1/metrics'
    return url


def _headers(value: str) -> dict[str, str]:
    headers: dict[str, str] = {}
    for pair in value.split(','):
        name, sep, text = pair.partition('=')
        if sep and (name := urllib.parse.unquote(name.strip())):
            headers[name] = urllib.parse.unquote(text.strip())
    return headers


def milliseconds(value: str | None, default: float) -> float:
    """::

        seconds = Pyjo.OpenTelemetry.OTLP.milliseconds(os.environ.get('OTEL_METRIC_EXPORT_INTERVAL'), 60)

    The seconds of an environment variable in milliseconds, or the default for
    one that is not set or is no positive number.
    """
    try:
        seconds = float(value or '') / 1000
    except ValueError:
        return default
    return seconds if 0 < seconds < math.inf else default


# An object of the JSON of a response, which the collector may leave out
def _object(value: Any) -> dict[str, Any]:
    return cast(dict[str, Any], value) if isinstance(value, dict) else {}


def _error(res: Any) -> str:
    # The message Status of a failure, which the Telemetry API of Google Cloud sends in Protobuf for a request in JSON too
    protobuf = (res.headers.content_type or '').startswith('application/x-protobuf')
    message = _protobuf_message(res.body) if protobuf else _object(res.json()).get('message')
    return f'{res.code} {res.message or res.default_message()}' + (f': {str(message)[:500]}' if message else '')


# The field "message" of a Status, its second one, and nothing of a body that is not one
def _protobuf_message(body: bytes) -> str | None:
    position = 0

    def varint() -> int:
        nonlocal position
        value = shift = 0
        while True:
            byte = body[position]
            position += 1
            value |= (byte & 0x7F) << shift
            if byte < 0x80:
                return value
            shift += 7

    try:
        while position < len(body):
            key = varint()
            match key & 7:
                case 0:
                    varint()
                case 1:
                    position += 8
                case 2:
                    size = varint()
                    if key >> 3 == 2:
                        return body[position : position + size].decode('utf-8', 'replace')
                    position += size
                case 5:
                    position += 4
                case _:
                    return None
    except IndexError:
        pass
    return None


def _retry_after(value: str | None) -> float | None:
    # A date is left out, as the backoff takes its place
    return float(value) if value is not None and value.strip().isdecimal() else None


# The mapping of Protobuf to JSON of OTLP: a 64-bit integer is a string, and an enum is a number
def _scope(scope_metrics: Pyjo.Metrics.Export.ScopeMetrics) -> dict[str, Any]:
    scope = scope_metrics.scope
    encoded: dict[str, Any] = {'name': scope.name}
    if scope.version:
        encoded['version'] = scope.version
    if scope.attributes:
        encoded['attributes'] = _attributes(scope.attributes)
    return {
        'scope': encoded,
        'metrics': [_metric(metric) for metric in scope_metrics.metrics],
        **_schema(scope_metrics.schema_url),
    }


def _schema(url: str | None) -> dict[str, str]:
    return {'schemaUrl': url} if url else {}


def _metric(metric: Pyjo.Metrics.Export.Metric) -> dict[str, Any]:
    data = metric.data
    encoded: dict[str, Any] = {'name': metric.name, 'description': metric.description, 'unit': metric.unit}
    if isinstance(data, Pyjo.Metrics.Export.Histogram):
        encoded['histogram'] = {
            'dataPoints': [
                {
                    **_point(point),
                    'count': str(point.count),
                    'sum': _double(point.sum),
                    'bucketCounts': [str(count) for count in point.bucket_counts],
                    'explicitBounds': [_double(bound) for bound in point.explicit_bounds],
                    'min': _double(point.min),
                    'max': _double(point.max),
                }
                for point in data.data_points
            ],
            'aggregationTemporality': int(data.aggregation_temporality),
        }
        return encoded

    points = [{**_point(point), **_number(point.value)} for point in data.data_points]
    if isinstance(data, Pyjo.Metrics.Export.Sum):
        encoded['sum'] = {
            'dataPoints': points,
            'aggregationTemporality': int(data.aggregation_temporality),
            'isMonotonic': data.is_monotonic,
        }
    else:
        encoded['gauge'] = {'dataPoints': points}
    return encoded


def _point(point: Pyjo.Metrics.Export.NumberDataPoint | Pyjo.Metrics.Export.HistogramDataPoint) -> dict[str, Any]:
    return {
        'attributes': _attributes(point.attributes),
        'startTimeUnixNano': str(point.start_time_unix_nano),
        'timeUnixNano': str(point.time_unix_nano),
    }


def _number(value: int | float) -> dict[str, Any]:
    if isinstance(value, int) and value in _INT64:
        return {'asInt': str(int(value))}
    return {'asDouble': _double(value)}


def _double(value: int | float) -> float | str:
    if math.isfinite(value):
        return float(value)
    return 'NaN' if math.isnan(value) else 'Infinity' if value > 0 else '-Infinity'


def _attributes(attributes: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [{'key': key, 'value': _value(value)} for key, value in attributes.items()]


def _value(value: Any) -> dict[str, Any]:
    if isinstance(value, bool):
        return {'boolValue': value}
    if isinstance(value, int) and value in _INT64:
        return {'intValue': str(int(value))}
    if isinstance(value, int | float):
        return {'doubleValue': _double(value)}
    if isinstance(value, str):
        return {'stringValue': value}
    return {'arrayValue': {'values': [_value(item) for item in value]}}


new = Pyjo_OpenTelemetry_OTLP.new
object = Pyjo_OpenTelemetry_OTLP
OTLP = Pyjo_OpenTelemetry_OTLP
