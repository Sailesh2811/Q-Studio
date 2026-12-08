# Qaulium SDK Manager (.NET)

Qaulium's own manager for the .NET SDKs and runtimes on your machine. **It is not Microsoft's .NET Install
Tool or any other Microsoft extension**; it is written by Qaulium and uses Microsoft's public, documented
`dotnet` command and `dotnet-install` script.

## Commands

| Command | What it does |
|---|---|
| Detect .NET | Finds `dotnet` (the `dotnetPath` setting, PATH, `DOTNET_ROOT`, the default install folders, this extension's own folder) and parses `--list-sdks`, `--list-runtimes` and `--info` into structured data. |
| List installed SDKs and runtimes | Every version with its location, and whether this extension installed it (only those may be removed). |
| Check global.json | Finds the `global.json` that applies to a workspace (searching parent folders, comments and trailing commas allowed), and says whether an installed SDK satisfies it under the documented `rollForward` rules (`patch`, `feature`, `minor`, `major`, their `latest*` forms and `disable`; default `latestPatch`; `allowPrerelease`). |
| Check runtimes for a target framework | For `net8.0`, `net6.0`, `netcoreapp3.1`, `netstandard2.0`, `net48`...: the runtime needed (`Microsoft.NETCore.App 8.0.0 or a newer 8.x`, plus ASP.NET Core or Windows Desktop on request), whether it is installed, the SDK major needed to build, and the exact install plan for what is missing. |
| Plan a .NET install | The exact official `dotnet-install` invocation for a version or channel (`https://dot.net/v1/dotnet-install.ps1` or `.sh`, with `-Channel`/`--channel`, `-Version`/`--version`, `-InstallDir`/`--install-dir`, `-NoPath`/`--no-path`, quality, runtime, architecture). Runs and downloads nothing. |
| Install .NET | Downloads the script, **logs its sha256**, and runs it into a per-user folder under this extension's data folder, streaming the script's progress to the Output channel. |
| Uninstall a version this extension installed | Removes `sdk/<version>` or `shared/<runtime>/<version>` from the extension's own folder, and only for versions it recorded installing. |
| Pin an SDK in global.json | Writes or updates `global.json` (atomically, keeping other keys). |
| Show how to use the per-user install | PATH and `DOTNET_ROOT` instructions for PowerShell or a POSIX shell. Text only: nothing is changed. |

## Safety

- **Install needs the `network` permission.** Without the grant nothing is downloaded or run, and the error
  says how to fix it. Pinning a SDK in `global.json` needs `project.files.write`.
- Installs go only to `<extension data>/dotnet`, never system-wide, never with administrator rights;
  `-NoPath` / `--no-path` keeps the script from touching PATH or `DOTNET_ROOT`.
- Only `https` downloads from `dot.net` and Microsoft's .NET download hosts are allowed (redirects too), with
  a 2 MB limit.
- Nothing is started through a shell. Every argument is validated (versions, channels and so on) before it
  reaches a command line.

## Limits

- **The script hash is logged, not pinned.** Microsoft publishes no stable checksum for `dotnet-install`,
  so the sha256 is recorded in the Output channel and in `installs.json` for audit, and a payload may pass
  `expectedSha256` to refuse any other script. Trust rests on TLS to Microsoft's hosts.
- Installing needs Windows PowerShell (`powershell.exe`) on Windows or `bash`, `curl` or `wget` on Linux/macOS.
- Workloads (`dotnet workload`), .NET Framework and Visual Studio are not managed.
- `uninstall` removes the SDK or runtime folders only; the shared `host/fxr` folder stays.
- A real install was tested only through an injected runner (no network in the tests); the command
  construction is tested exhaustively, and detection is tested against a stand-in `dotnet` that prints
  real-format output.
