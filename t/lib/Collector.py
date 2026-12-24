import Pyjo.JSON
import Pyjo.Metrics
import Pyjo.Server.Daemon
import Pyjoyment

import atexit
import gzip


# The collectors stop at the end of the test, as a socket that the garbage collector closes is a warning
_collectors = []


@atexit.register
def _stop():
    for collector in _collectors:
        collector.daemon.stop()


# A collector of OTLP in the event loop of the test, which keeps the requests, and answers with the responses given, each
# a status, a JSON or bytes, and the headers, and then with 200
class Collector:
    def __init__(self, *responses):
        self.requests = []
        self.responses = list(responses)
        app = Pyjoyment.new()
        app.log.level = 'fatal'
        app.metrics = Pyjo.Metrics.new()
        app.routes.post('/*signal').to(cb=self.collect)
        listen = ['http://127.0.0.1']
        self.daemon = Pyjo.Server.Daemon.new(app=app, listen=listen, silent=True).start()
        self.port = self.daemon.ports()[0]
        self.endpoint = f'http://127.0.0.1:{self.port}'

        _collectors.append(self)

    def collect(self, c):
        body = c.req.body
        if c.req.headers.header('Content-Encoding') == 'gzip':
            body = gzip.decompress(body)
        path, headers = str(c.req.url.path), c.req.headers.to_dict()
        self.requests.append({'path': path, 'headers': headers, 'body': body, 'json': Pyjo.JSON.decode_json(body)})
        status, content, headers = self.responses.pop(0) if self.responses else (200, {}, {})
        for name, value in headers.items():
            c.res.headers.header(name, value)
        if isinstance(content, bytes):
            c.render(data=content, status=status)
        else:
            c.render(json=content, status=status)


# The metrics of a request by their names, and the resource
def metrics(request):
    return {
        metric['name']: metric
        for resource_metrics in request['json']['resourceMetrics']
        for scope_metrics in resource_metrics['scopeMetrics']
        for metric in scope_metrics['metrics']
    }


def resource(request):
    attributes = request['json']['resourceMetrics'][0]['resource']['attributes']
    return {attribute['key']: next(iter(attribute['value'].values())) for attribute in attributes}


if __name__ == '__main__':
    from Pyjo.Test import plan

    plan(skip_all='a module of the tests')
