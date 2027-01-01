# The rw playground

A web page to write rw, run it, and share it by URL. The server is written in rw, with the web
framework in [`examples/web.rw`](../examples/web.rw). The design is in
[spec 128](../docs/specs/128-playground.md).

## Running it

It needs `rwc`, and Docker to run the programs of visitors in.

```sh
docker pull ghcr.io/rwlang-org/rw     # or, in the repository: docker build -t rw . and PLAYGROUND_IMAGE=rw
cd playground
rwc run main.rw                       # http://127.0.0.1:8080
```

| Variable | Default | Meaning |
|---|---|---|
| `PLAYGROUND_PORT` | `8080` | port, on all IPv4 interfaces |
| `PLAYGROUND_IMAGE` | `ghcr.io/rwlang-org/rw` | image with `rwc`. It is never pulled by itself |
| `PLAYGROUND_DATA` | `data` | directory of shared programs, one file each |
| `PLAYGROUND_SITE` | `.` | directory with `index.html`, `run.sh`, and `static/` |
| `PLAYGROUND_JOBS` | `4` | programs that run at the same time, each with up to 1 CPU and 512 MiB |
| `PLAYGROUND_MAX_PROGRAMS` | `100000` | how many programs can be shared, each up to 64 KiB |

## Before it is open to the internet

It runs code of strangers. Each program gets a container of its own without network,
capabilities, or a file system to write to, but containers share the kernel of the host.

- Use a machine with nothing else on it, whose loss would not matter. The server can control
  Docker, which is as good as being root.
- Consider [gVisor](https://gvisor.dev/docs/user_guide/quick_start/docker/) as the default
  runtime of Docker. It puts a second kernel in between.
- Put a reverse proxy in front for HTTPS and for a limit of requests per client, which the
  server does not have. Close the port of the server to everything else.
- There is no way to delete a shared program other than deleting its file.

## API

| Request | Body | Answer |
|---|---|---|
| `POST /api/run` | `{"code": "..."}` | `{"stage": "compile" or "run", "status": 0, "timeout": false, "stdout": "", "stderr": ""}` |
| `POST /api/programs` | `{"code": "..."}` | `{"id": "..."}`; its page is `/p/ID` |
| `GET /api/programs/ID` | | `{"code": "..."}` |

An error has a status of 400 or more, and `{"error": "..."}`.
