# Databases

> **Status: Not in this release** on hosted (production) Studio: Databases are closed there (`features.databases: false`; the driver needs the Docker socket). It works on a laptop install (`qstudio serve` or `docker compose up`); hosted Studio answers its API with 404 `not_enabled`.

Add PostgreSQL, MariaDB, a Redis-compatible key-value store (Valkey) or a
MongoDB-compatible document database (DocumentDB, preview) to a project. Each
environment gets its own; services, jobs and functions in the same project and
environment reach them by a private name, and nothing is reachable from the
internet.

| engine | version | backups | console |
|---|---|---|---|
| PostgreSQL | 17 | logical (`pg_dump`) and, with `pitr: true`, point-in-time recovery | SQL |
| MariaDB | 11.8 | logical (`mariadb-dump`) | SQL |
| Valkey | 8.1 | snapshot | keys and commands |
| DocumentDB (preview) | 1.0 | physical copy | documents |

Operators: the full reference, including what is enforced and what is only
accounted, is in [DATABASES.md](../deploy/DATABASES). Every spec field:
[deploy-file reference](../deploy/reference/deploy-file#kind-database).

## Tutorial: create, query, connect

<!-- doctest: stack -->
```bash
export QSTUDIO_URL=${QSTUDIO_URL:-http://localhost:8080/api}
qstudio login --url "$QSTUDIO_URL" --email you@example.com
```

Create one. The answer shows what it costs per hour and month in batteries;
`--wait` (the default) returns when it is ready:

<!-- doctest: stack timeout="300" expect="Ready" -->
```sh
qstudio db create main --engine postgres --size small --project db-demo
```

The console runs one statement at a time and is **read-only by default**: the
database itself refuses writes in that mode (a read-only user in a read-only
transaction, not string matching). Org admins can use write mode; dropping or
truncating tables, or deleting or updating every row, also asks for `--confirm`.

<!-- doctest: stack -->
```sh
qstudio db sql main "CREATE TABLE items (id int PRIMARY KEY, qty int)" --write --project db-demo
qstudio db sql main "INSERT INTO items VALUES (1, 5), (2, 7)" --write --project db-demo
qstudio db sql main "SELECT * FROM items ORDER BY id" --project db-demo
if qstudio db sql main "DELETE FROM items WHERE id = 1" --project db-demo; then exit 1; else echo "refused in read mode, as expected"; fi
```

`qstudio db connect-string main` prints the private URL with its password (the
reveal is recorded in the audit log). The host, `main.database.internal`, is
reachable only from the same project and environment:

<!-- doctest: stack -->
```sh
qstudio db connect-string main --project db-demo | sed 's/:[^:@]*@/:***@/'
```

## Connect a service

::: v-pre

Reference the database's outputs in a service's, job's or function's
environment. Secrets are injected when it starts and are never stored in its
settings; a workload can bind as many databases as it needs:

<!-- doctest: plan -->
```yaml
version: 1
project: db-demo
environment: development
resources:
  - kind: database
    name: main
    spec: {engine: postgres, size: small, storage_gb: 5, pitr: true}
  - kind: database
    name: cache
    spec: {engine: valkey, size: nano}
  - kind: service
    name: api
    spec:
      source: {type: image, image: "python:3.12.15-slim", command: [python, -m, http.server, "8000"]}
      health: {path: /}
      env:
        DATABASE_URL: ${{ database.main.private_url }}
        REDIS_URL: ${{ database.cache.private_url }}
        ORDERS_HOST: ${{ database.main.host }}
```

:::

`qstudio plan -f <file>` shows the order (databases first) and the cost;
`qstudio apply -f <file>` creates them. Deleting a database something
references is refused (409) until the reference is gone.

Clean up the tutorial's database (a final backup is taken first unless you say
`--no-final-backup`; the data volume is kept for 24 hours, backups until you
delete them):

<!-- doctest: stack -->
```sh
qstudio db rm main --confirm main --no-final-backup --project db-demo
```

## Backups and restore

Backups run daily at 03:00 UTC by default and on demand
(`qstudio db backup main`); the last 7 daily and 4 weekly ones are kept, each
stored in Storage with its size and sha256. A restore always creates a **new**
database; with `pitr: true` (PostgreSQL) you can restore to any time in the last
7 days. Every week the newest backup of each database is restored into a
throwaway database and its tables and rows are counted (a restore drill); the
result is shown with the database. Step by step:
[Back up and restore a database](../deploy/tutorials/backup-restore).

## Day-to-day

- **Bigger or smaller**: change `size` or `storage_gb`; storage cannot be made
  smaller than what is stored. On Docker the storage size is tracked and warned
  about (`Degraded` above it, `StorageNearlyFull` at 80 %), not a hard limit.
- **Settings**: `parameters` takes the engine's supported settings
  (`GET /v1/platform/databases/engines`); a change restarts the database, inside
  the `maintenance_window` if you set one.
- **Connection pooling** (`pooler: true`, PgBouncer at
  `pooler.<name>.database.internal:6432`) and **read replicas** (`replicas: 1`,
  at `read.<name>.database.internal`) for PostgreSQL. Replicas cannot be
  promoted yet; there is no automatic failover on one machine.
- **Users**: `POST /v1/platform/databases/<id>/users {username, role}`
  (`readonly`, `readwrite`, `admin`; the password is shown once).
- **Upgrades**: when a newer minor version is pinned, the database shows it;
  an upgrade takes a backup first and rolls back by itself if the new version
  does not start. Major versions are not changed in place (restore a backup
  into a new database instead).
- **Delete**: `qstudio db rm main --confirm main` takes a final backup; the
  data is kept for 24 hours, the backups until you delete them.

Not built: writing a workflow's run results directly into a bound database
(the workflow runtime does not read bound variables; it is an open decision).
The quantum Function template writes to PostgreSQL and a bucket instead:
[Store results in PostgreSQL and a bucket](../deploy/tutorials/results-postgres-bucket).
