# Agent Guide: Pyjo-OpenTelemetry

## Overview

`Pyjo.OpenTelemetry` sends the metrics of `Pyjo.Metrics` to a collector of
OpenTelemetry with OTLP, and `Pyjoyment.Plugin.OpenTelemetry` does it while the
server of an application runs, in a distribution of its own, as the backends
of the metrics change on their own. The conventions are those of Pyjoyment:
read its `AGENTS.md` in the checkout next to this one, `../Pyjoyment/AGENTS.md`,
and its skill `distributions`. The repository shares its workflows and linters
with the one of Pyjo-Prometheus.

## How it works

- `Pyjo.OpenTelemetry.OTLP` is the exporter, which knows the protocol and the
  environment variables of the specification, and
  `Pyjo.OpenTelemetry.MetricReader` is the reader with the timer, the
  `PeriodicExportingMetricReader` of the SDK. The package has room for the
  traces, which would have an exporter method and a processor of their own.
- The encoding is `http/json`, as JSON needs no library, where Protobuf would;
  the specification has `http/protobuf` as the default, and a collector takes
  both on the same port. A 64-bit integer is a string, an enum a number, and
  `NaN` and the infinities are strings.
- An export has a user agent of its own, which it closes: a connection that is
  kept alive for a minute is of no use, and a user agent of its own is safe
  between the threads and after a fork. Its `metrics` are ones that nobody
  reads, as the requests of the exporter would be in the next export.
- `timeout` is the time of the whole export with its retries, which the
  specification does not let a retry begin anew. The last export of a server
  that stops is not retried.
- `authorize` and `max_data_points` are what a backend of a cloud needs without
  a collector. The distribution knows no cloud: the application gives it the
  callable of another distribution, and none of them depends on the other.
  `authorize` gets the whole transaction, after the compression, as a signature
  is of the body too, and once for each attempt, as it has a time. It is not
  called again when it fails, as the retries of a token are those of whoever
  asks for it.
- The requests of a split export go one after another, on one connection and
  within one `timeout`. A failure that is sent again, as a 503, is one of the
  backend rather than of the request, so the ones after it wait.
- Each process sends its own metrics, and `workers` of the reader is false, as
  the backend would sum them again. The reader gives the resource a
  `service.instance.id` of the process, which the state of a fork starts anew,
  as the reader is added before the fork. An ID that the resource has is left
  as it is, with a warning of the plugin in a worker of a fork, as the workers
  would write the same series.
- The threads of `Pyjo.Server.Prethread` share the reader: each has a timer in
  its event loop, and the first one that comes after the end of an interval
  exports, so that the export goes on when a thread ends. The last thread that
  stops sends the last export.
- The plugin starts the reader in the hook `after_server_start`, once in each
  process and thread, and sends the last export in `after_server_stop`, whose
  promise the server waits for. `Pyjo.Server.ASGI` has no start of the server
  but `before_server_start` of its lifespan, in an event loop that runs
  already, where the plugin starts the reader too; before the event loop runs,
  as in the manager of `Pyjo.Server.Prefork`, it does not.
- An event function of `Pyjo.Server.Lambda` has no event loop between the
  invocations, and no end of the server, so the plugin flushes the reader in the
  event `finish` of the transaction, which comes outside of the event loop. It
  tells such a request by `lambda.event` of its environment, not by
  `AWS_LAMBDA_FUNCTION_NAME`, which a daemon behind the Lambda Web Adapter has
  too. The export has no retry and ends half a second before the invocation
  does, as a collector that does not answer would otherwise fail the function,
  whose response is not sent yet. `service.instance.id` is made with the first
  metrics, not with the reader, as the environments that SnapStart restores
  share the state of one initialization.
- The plugin takes the modules from `importlib.import_module` as `Any`, as
  pyright takes the regular package `Pyjo` of Pyjoyment, which hides the
  modules of the checkout.
- The metrics of the process and of Python are those of `Pyjo.Metrics.Runtime`,
  which the application adds to its metrics, and not an option of the plugin,
  as every exporter of the same metrics gets them.

## Development

The distribution depends on Pyjoyment only. Its lowest version is the one that
has what the modules use, and only `dependencies` of `pyproject.toml` names it.
A pull request of Renovate that raises it is merged when they need the newer
release, and closed otherwise: Lock file maintenance moves `uv.lock`, which CI
tests with, to the newest release either way. While they need a change of
Pyjoyment that is not released yet, `[tool.uv.sources]` of `pyproject.toml`
takes it from the branch `main` of its Git repository, at the commit of
`uv.lock`, which `uv lock --upgrade-package pyjoyment` moves, and not from a
path to the checkout next to this one: uv applies the sources of a dependency
of Git, so whoever installs the distribution from Git would get a subdirectory
of this repository that does not exist. The tests lay the checkout next to
this one over it with `--with-editable`, so that they test what is there:

```sh
mise exec -- uv sync
mise exec -- uv run --with-editable ../Pyjoyment python -m Pyjo.Prove -l -r t
```

Perl's `prove` runs them too, with `.proverc`, under `uv run`, whose `python`
is the one of the environment, where Pyjoyment and the distribution are installed:

```sh
mise exec -- uv run --with-editable ../Pyjoyment prove -r t
```

The workflow Tests runs the tests against the Pyjoyment of `uv.lock`, without
`--with-editable`, so that a pull request tests what an installation gets. A
dispatch with `pyjoyment-ref`, a branch, a tag or a commit of Pyjoyment,
installs its Pyjoyment of Git over it with `uv run --with`, not editable, as
an installation from Git gets it. It ends with the job `Tests`, the one check
of it that the ruleset of `main` requires, as in Pyjoyment.

Trunk checks the files with the linters of Pyjoyment, from `.trunk/trunk.yaml`:

```sh
trunk check --all
```

actionlint is the one of the maintained fork kjanat/actionlint, whose releases
continue those of rhysd/actionlint after 1.7.12, as in Pyjoyment: `downloads`
in `.trunk/trunk.yaml` replaces the URLs of the plugin with those of the fork,
whose files have the same names.

Biome formats and lints JSON, Markdown and YAML, with `biome.jsonc`, in the
place of prettier, markdownlint and yamlfmt, as in Pyjoyment, and yamllint
checks what Biome does not, as the duplicated keys. The version of Biome is
the pinned one of `.trunk/trunk.yaml`, where `!` keeps it from
`trunk upgrade`, and which Renovate bumps: the repository has no
`package.json` of its own. Renovate cannot run `biome migrate` nor
`biome format`, so the workflow Biome Migrate runs them with
`npx --yes @biomejs/biome@<version>` of that version, migrates `biome.jsonc`
and formats the files that the new version formats otherwise, which Trunk Check
would fail on, on the branch of Renovate, and commits them with the token of
the workflow, as the author that `gitIgnoredAuthors` of `.renovaterc.json`
names, so that Renovate keeps updating the branch, and starts the checks of the
commit with `workflow_dispatch`; anywhere else, a file that this Biome would
migrate or format fails the check. The token cannot change a workflow, so a
file of `.github/workflows` that the new Biome formats otherwise fails the push
of the commit, and is formatted by hand. The definition of
Biome in `.trunk/trunk.yaml` is the one of Pyjoyment, which explains why it is
not the one of the plugin of Trunk.

Its pyright needs the environment of `uv sync`, `.venv`, which `tool.pyright` of
`pyproject.toml` names, as the modules import Pyjoyment; Trunk Check
of CI runs `uv sync` first. The examples, the tests and `docs/conf.py` are not
checked by pyright: for them it takes the regular packages of Pyjoyment, which
hide the modules of the checkout.

The documentation is the docstrings of the modules, which autodoc imports, the
plugin on `docs/index.rst`, and the example from `examples/`, included, never
copied, as in Pyjoyment. Read the Docs installs it with `uv sync` of `uv.lock`
and the group `docs`, so that it builds with the versions of the
lock, as the workflow Docs does, with `-W`:

```sh
mise exec -- uv run --group docs --with-editable ../Pyjoyment sphinx-build -W --keep-going -b html docs docs/_build/html
```

`t/OpenTelemetry_OTLP.py` tests the encoding, the requests, the retries and the
environment variables, against the collector of `t/lib/Collector.py`, a server
in the event loop of the test, and `t/OpenTelemetry_proto.py` reads a request
with the messages of OTLP of `opentelemetry-proto`, of the group `test`, which
uv installs by default, without which it is skipped.
`t/OpenTelemetry_MetricReader.py` tests the timer, the threads and the fork,
and `t/OpenTelemetry_lite_app.py` the plugin, with the servers in processes of
their own. `t/docs` runs the examples of the docstrings, as the one of
Pyjoyment does, and `t/examples.py` the example. The collector itself shows
that it takes the requests, with the exporter `debug` of its default
configuration:

```sh
docker run --rm -p 4318:4318 otel/opentelemetry-collector
```

## Releases

The releases are those of Pyjoyment, with its workflows: a release is a tag of
the version of `pyproject.toml`, without a `v`, as `0.1.0`, which Automated
version sets with `uv version`, the components of its `--bump` from a list, as
`patch dev` or `minor rc`, or the version of `manual`, in the pull request of
the branch `automated/version`. After a release, a pre-release goes with the
release that it comes before, as PEP 440 orders `0.1.0.dev1` before `0.1.0`,
so `dev` alone after `0.1.0` fails. Automated tag tags the merge commit of
that pull request when it is merged, or with a comment `/tag` of a maintainer
on it, and starts Release on the tag. A development version, as `0.1.1.dev1`,
is not tagged. The version is static in `pyproject.toml`, as `uv version`
cannot set a dynamic one, and `__version__` of the module reads it from the
metadata of the distribution.

Each release has a milestone of GitHub named after its version, as `0.1.1`,
which holds the pull requests and the issues that go into it, so that the
milestone says what the diff and the notes of the release have. A pull
request that a maintainer or an agent opens gets the milestone of the next
release when it is opened, as `gh pr create --milestone 0.1.1`, and so does
the issue that it closes, as the change is then on its way into that
release. A pull request of Renovate, which gives none, gets the milestone of
the next release when it is merged, as an update of a dependency goes into
that release too. An issue alone waits for its triage without a milestone, and
so does a pull request of a workflow, as Automated version, whose change is
the version or the tools of the repository. After a release, its milestone
is closed, and the milestone of the next release is named after the version of
`pyproject.toml` without its pre-release, as `0.1.1` of `0.1.1.dev1`, or the
next patch release while the version is still the one released, and is
renamed when a bump changes it.

Release builds the sdist and the wheel, attests their build provenance with
`actions/attest`, and makes a draft of the GitHub release with them, whose
notes are rewritten before it is published, and an SBOM in SPDX, attested
with them. The distribution bundles nothing, unlike the package of Pyjoyment, whose
SBOM lists the JavaScript libraries of its package, so the SBOM is what an
installation of the wheel gets: the distribution and its dependencies, as
Pyjoyment, at the versions of `uv.lock`, installed in a virtual environment of
their own, which Syft scans. Syft on `uv.lock` itself would
take its dependency groups too, as Sphinx, which an installation does not get.
The sdist does not carry the SBOM, as the one of Pyjoyment does, as it is made
of the wheel, which is built after the sdist.

The workflow PyPI, run manually, publishes the files of the latest published
release, or of the release of the tag of its input, on PyPI once their
attestations of Release verify, in the environment `publishing`, which waits
for an approval and takes `main` and tags only. The trusted publisher of PyPI
names `pypi.yaml` and that environment.

```sh
gh attestation verify pyjo_opentelemetry-0.1.0.tar.gz -R pyjoyment/Pyjo-OpenTelemetry
```
